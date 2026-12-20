import type { ForecastDisplay } from "../lib/forecast-display";

export default function ForecastTiming({
  view, t, unit, mode = "published",
}: {
  view: ForecastDisplay;
  t: (key: string) => string;
  unit?: string;
  mode?: "published" | "archive" | "research";
}) {
  return (
    <div className="mb-3 flex flex-wrap gap-x-4 gap-y-1 text-xs text-gray-600" aria-live="polite">
      {view.recorded && mode === "published" && <span>{t("latestFoodcastRecord")}: <time dateTime={view.recorded.date}>{view.recorded.date}</time> · ₱{view.recorded.value.toFixed(2)}{unit ? ` / ${unit}` : ""}</span>}
      {view.issuedOrigin && mode === "published" && <span>{t("savedIssueOrigin")}: <time dateTime={view.issuedOrigin}>{view.issuedOrigin}</time></span>}
      {mode === "archive" ? <span>{t("forecastArchiveNotLive")}</span>
        : mode === "research" ? <span>{t("forecastResearchNotLive")}</span>
        : view.status !== "current" && <span className="font-semibold">{t(view.status === "stale" ? "staleSavedForecast" : view.status === "pending" ? "checkingCurrentForecast" : "currentForecastUnavailable")}</span>}
    </div>
  );
}
