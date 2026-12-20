import { createHash } from "node:crypto";
import { readFileSync, statSync } from "node:fs";
import path from "node:path";
import historicalManifest from "../../../lib/historical-accuracy.json";
import { archivedDailyBacktest, backtestIdentityFromQuery, BACKTEST_SOURCE } from "../../../lib/forecast-backtest";
import { parseCsv } from "../../../lib/historical-performance.server";
import { createSavedHistoryArtifactReader } from "../../../lib/saved-history-artifact.mjs";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";
const headers = { "Cache-Control": "no-store" };
const archivedHash = Object.entries(historicalManifest.input_hashes)
  .find(([filename]) => filename.replaceAll("\\", "/").endsWith("/daily7/saved_predictions.csv"))?.[1];
const hash = (text: string) => createHash("sha256").update(text, "utf8").digest("hex");

const readArchive = createSavedHistoryArtifactReader({
  statFile: (filePath) => statSync(filePath, { bigint: true }),
  readText: (filePath) => readFileSync(filePath, "utf8"),
  parse: (text) => {
    if (historicalManifest.evidence !== "historical_saved_predictions_not_deployment_verification"
      || historicalManifest.model_id !== BACKTEST_SOURCE.modelId
      || historicalManifest.contract_id !== BACKTEST_SOURCE.contractId || !archivedHash
      || (hash(text) !== archivedHash && hash(text.replace(/\r\n/g, "\n").replace(/\n/g, "\r\n")) !== archivedHash)) return [];
    return archivedDailyBacktest(parseCsv(text));
  },
});

export function GET(request: Request) {
  const identity = backtestIdentityFromQuery(new URL(request.url).searchParams);
  if (!identity) return Response.json({ error: "Exact product identity required" }, { status: 400, headers });

  // Traced as a server file for this route. Missing or unrecognized bytes are no evidence.
  const filePath = path.join(process.cwd(), "artifacts", "accuracy", "saved_predictions.csv");
  const points = readArchive(filePath).filter(row => row.identity === identity).map(row => row.point);
  return Response.json({ ...BACKTEST_SOURCE, identity, points }, { headers });
}
