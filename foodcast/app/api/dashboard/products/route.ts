// Old browser bundles keep using this same-origin URL after a Vercel alias moves.
export const dynamic = "force-dynamic";
export const revalidate = 0;

const empty = { "Cache-Control": "no-store, max-age=0", "Retry-After": "30" };
const isDay = (value: unknown): value is string => {
  if (typeof value !== "string" || !/^\d{4}-\d{2}-\d{2}$/.test(value)) return false;
  const date = new Date(value + "T00:00:00Z");
  return Number.isFinite(date.getTime()) && date.toISOString().slice(0, 10) === value;
};
const unavailable = () => Response.json({ error: "Legacy dashboard unavailable" }, { status: 503, headers: empty });

export async function GET() {
  const base = process.env.NEXT_PUBLIC_SUPABASE_URL, key = process.env.NEXT_PUBLIC_SUPABASE_ANON_KEY;
  if (!base || !key) return unavailable();
  try {
    const url = new URL("/functions/v1/foodcast/dashboard-products", base);
    const config = new URL(base);
    const local = ["127.0.0.1", "localhost", "[::1]"].includes(url.hostname);
    if (config.username || config.password || (url.protocol !== "https:" && !(local && url.protocol === "http:"))) {
      return unavailable();
    }
    const response = await fetch(url, { method: "GET", redirect: "error", cache: "no-store",
      headers: { apikey: key, Authorization: `Bearer ${key}` }, signal: AbortSignal.timeout(10_000) });
    if (!response.ok || response.headers.has("X-Foodcast-Publication-Contract")) return unavailable();
    const rows: unknown = await response.json();
    if (!Array.isArray(rows) || !rows.length) return unavailable();
    // Mixed-version bodies signal a misrouted provider; do not return a partial v2 response as v1.
    if (rows.some(row => row && Object.hasOwn(row, "forecastAvailability"))) return unavailable();
    const output = [];
    for (const row of rows) {
      // The old client performs price arithmetic without a null check. Never substitute a number.
      if (!row || typeof row.id !== "string" || !row.id.trim() || typeof row.name !== "string" || !row.name.trim()
        || typeof row.currentPrice !== "number" || !Number.isFinite(row.currentPrice) || row.currentPrice <= 0
        || typeof row.predictedPrice !== "number" || !Number.isFinite(row.predictedPrice) || row.predictedPrice <= 0
        || !isDay(row.lastActualDate) || !Object.hasOwn(row, "forecastDate")) continue;
      // Old query fallbacks can start after the last observation. Do not impose v2 issuance rules here.
      if ((row.forecastSource !== "model" && row.forecastSource !== "trend_fallback") ||
        (row.forecastDate !== null && !isDay(row.forecastDate))) continue;
      const { id, name, category, image, variant, origin, currentPrice, predictedPrice, unit,
        lastActualDate, forecastDate, forecastSource } = row;
      output.push({ id, name, category, image, variant, origin, currentPrice, predictedPrice, unit,
        lastActualDate, forecastDate, forecastSource });
    }
    if (!output.length) return unavailable();
    return Response.json(output, { headers: {"Cache-Control":"no-store, max-age=0"} });
  } catch {
    return unavailable();
  }
}
