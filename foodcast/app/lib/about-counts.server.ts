import "server-only";

interface AboutCounts {
  catalogProductCount: number | null;
  forecastRowCount: number | null;
}

const unavailable: AboutCounts = { catalogProductCount: null, forecastRowCount: null };

function readCount(value: string | null): number | null {
  if (value === null || !/^(0|[1-9]\d{0,15})$/.test(value)) return null;
  const count = Number(value);
  return Number.isSafeInteger(count) ? count : null;
}

export async function fetchAboutCounts(): Promise<AboutCounts> {
  const base = process.env.NEXT_PUBLIC_SUPABASE_URL;
  const key = process.env.NEXT_PUBLIC_SUPABASE_ANON_KEY;
  if (!base || !key) return unavailable;

  try {
    const url = new URL("/functions/v1/foodcast-v2/about-counts", base);
    const configured = new URL(base);
    const loopback = ["127.0.0.1", "localhost", "[::1]"].includes(url.hostname);
    if (configured.username || configured.password ||
        (url.protocol !== "https:" && !(url.protocol === "http:" && loopback))) return unavailable;

    // A fixed HEAD request cannot read forecast rows, even if the count
    // endpoint is missing on an older provider. There is no quote fallback.
    const response = await fetch(url, {
      method: "HEAD",
      headers: { apikey: key, Authorization: "Bearer " + key },
      redirect: "error",
      cache: "no-store",
      signal: AbortSignal.timeout(6_000),
    });
    if (!response.ok || response.body !== null
      || response.headers.get("X-Foodcast-Publication-Contract") !== "dated-v2") return unavailable;
    return {
      catalogProductCount: readCount(response.headers.get("X-Foodcast-Catalog-Product-Count")),
      forecastRowCount: readCount(response.headers.get("X-Foodcast-Forecast-Row-Count")),
    };
  } catch {
    return unavailable;
  }
}
