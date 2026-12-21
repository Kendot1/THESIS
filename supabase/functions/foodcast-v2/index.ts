// Dated publication reads only. Keep the deployed legacy foodcast function unchanged.
import { serve } from "https://deno.land/std@0.168.0/http/server.ts"
import {
  mapDashboardSummary,
  noDashboardPublication,
  normalizeSeriesUnit,
  productSeriesKey,
} from "./dashboard.ts"
import type { DashboardPublication } from "./dashboard.ts"
import {
  buildForecastSequenceData,
  manilaIssueDay,
  meanFirstWeek,
  publishedModelVintage,
  publishedPeriodRows,
} from "./forecast.ts"
import type { SavedPeriodPrediction } from "./forecast.ts"
import { createSupabaseClient, statusForError, checkRateLimit, MemoryCache } from "./upstream.ts"

const corsHeaders = {
  "Access-Control-Allow-Origin": "*",
  "Access-Control-Allow-Methods": "GET, HEAD, OPTIONS",
  "Access-Control-Expose-Headers": "X-Foodcast-Publication-Contract",
  "X-Foodcast-Publication-Contract": "dated-v2",
  "Access-Control-Allow-Headers":
    "authorization, x-client-info, apikey, content-type",
}
function getSupabase() {
  return createSupabaseClient()
}

function slugify(text: string) {
  return text.toString().toLowerCase().trim().replace(/\s+/g, "-").replace(/[^\w\-]+/g, "").replace(/\-\-+/g, "-");
}

const DEFAULT_PRODUCT_IMAGE = "https://images.unsplash.com/photo-1610348725531-843dff563e2c?auto=format&fit=crop&q=80&w=800";

async function fetchAllPaginated(queryFactory: (start: number, end: number, includeCount: boolean) => any, pageSize = 1000): Promise<any[]> {
  const first = await queryFactory(0, pageSize - 1, true);
  if (first.error) throw first.error;
  const allData: any[] = [...(first.data ?? [])];
  if (allData.length < pageSize) return allData;
  if (Number.isSafeInteger(first.count) && first.count >= allData.length) {
    // Offset pages are independent once the filtered count is known. Keep
    // database pressure bounded and concatenate in original offset order.
    for (let start = pageSize; start < first.count; start += pageSize * 4) {
      const offsets = Array.from({ length: Math.min(4, Math.ceil((first.count - start) / pageSize)) },
        (_, i) => start + i * pageSize);
      const pages = await Promise.all(offsets.map(offset => queryFactory(offset, offset + pageSize - 1)));
      for (const page of pages) {
        if (page.error) throw page.error;
        allData.push(...(page.data ?? []));
      }
    }
    return allData;
  }
  // Compatibility for callers without a count.
  for (let start = pageSize; ; start += pageSize) {
    const { data, error } = await queryFactory(start, start + pageSize - 1);
    if (error) throw error;
    allData.push(...(data ?? []));
    if (!data || data.length < pageSize) return allData;
  }
}

// ── /products ────────────────────────────────────────────
const productsCache = new MemoryCache<any[]>(300_000, 600_000); // 5 min fresh, 10 min SWR

async function handleProducts(url?: URL) {
  const cached = await productsCache.getOrFetch(() => loadProducts());
  const today = manilaIssueDay(new Date());
  // The five-minute cache may straddle midnight in Manila. Expire the cached
  // display without relabeling its origin, querying again, or editing history.
  const allProducts = cached.map(product => product.forecastAvailability === "current"
    && product.forecastOriginDate < today ? {
      ...product,
      forecastAvailability: "stale",
      predictedPrice: null,
      sentiment: "Neutral",
      dailyForecast: [],
      forecastData: product.forecastData.filter((point: { actual: number | null }) => point.actual != null),
    } : product);

  if (!url) return allProducts;

  const pageParam = url.searchParams.get("page");
  const limitParam = url.searchParams.get("limit");
  const categoryParam = url.searchParams.get("category")?.trim();
  const searchParam = url.searchParams.get("search")?.trim();
  const liteParam = url.searchParams.get("lite") === "true";

  let filtered = allProducts;
  if (categoryParam && categoryParam !== "All") {
    filtered = filtered.filter((p: any) => p.category?.toLowerCase() === categoryParam.toLowerCase());
  }
  if (searchParam) {
    const q = searchParam.toLowerCase();
    filtered = filtered.filter((p: any) => p.name?.toLowerCase().includes(q));
  }

  // Lazy loading: strip heavy 365-day forecastData if caller asked for lite listing
  const formatItem = (p: any) => {
    if (liteParam) {
      const { forecastData: _unused, ...lite } = p;
      return lite;
    }
    return p;
  };

  const hasPagination = pageParam !== null || limitParam !== null;
  if (hasPagination) {
    const page = Math.max(1, parseInt(pageParam || "1", 10) || 1);
    const limit = Math.min(Math.max(1, parseInt(limitParam || "20", 10) || 20), 100);
    const total = filtered.length;
    const startIndex = (page - 1) * limit;
    const items = filtered.slice(startIndex, startIndex + limit).map(formatItem);

    return {
      items,
      pagination: {
        page,
        limit,
        total,
        totalPages: Math.ceil(total / limit),
      },
    };
  }

  if (liteParam || categoryParam || searchParam) {
    return filtered.map(formatItem);
  }

  return allProducts;
}

// Product charts load the selected series on demand. The list endpoint keeps
// its one-year window so catalog pages do not ship the entire price database.
const publicationCache = new MemoryCache<{ forecastRun: any; predsByProductId: Map<string, any[]> }>(300_000, 600_000);

function loadSharedPublication() {
  return publicationCache.getOrFetch(async () => {
    const supabase = getSupabase();
    const runResponse = await supabase.from("forecast_runs").select("id, model_run_id, generated_at, metrics")
      .order("generated_at", { ascending: false }).order("id", { ascending: false }).limit(1).maybeSingle();
    if (runResponse.error) throw runResponse.error;
    const forecastRun = runResponse.data;
    const predRows = forecastRun ? await fetchAllPaginated((start, end) => supabase
      .from("forecast_values").select("product_id, prediction_date, predicted_price, forecast_horizon, forecast_origin_date, target_period_start, target_period_end, forecast_step, covered_days, period_days, confidence_score, confidence_level")
      .eq("run_id", forecastRun.id).order("product_id").order("forecast_horizon").order("forecast_step").range(start, end)) : [];
    const predsByProductId = new Map<string, any[]>();
    const confidenceEvidenceValidated = forecastRun?.metrics?.evaluation_source === "chronological_validation"
      && forecastRun?.metrics?.confidence_evaluation_source === "chronological_validation";
    for (const pred of predRows) {
      const safePrediction = confidenceEvidenceValidated ? pred : {
        ...pred, confidence_score: null, confidence_level: "Insufficient data",
      };
      if (!predsByProductId.has(pred.product_id)) predsByProductId.set(pred.product_id, []);
      predsByProductId.get(pred.product_id)!.push(safePrediction);
    }
    return { forecastRun, predsByProductId };
  });
}

async function loadProducts() {
  const supabase = getSupabase()

  const now = new Date();
  const oneYearAgo = new Date(now);
  oneYearAgo.setDate(oneYearAgo.getDate() - 365);
  const sinceDate = oneYearAgo.toISOString().split("T")[0];

  const [productRows, priceRows, { forecastRun, predsByProductId }] = await Promise.all([
    fetchAllPaginated((s, e) => supabase.from("products").select("id, name, variant, origin, category, unit, image_url, description", { count: "exact" }).order("id").range(s, e)),
    fetchAllPaginated((s, e) => supabase.from("food_prices").select("product_name, product_category, product_variant, origin, price_index, report_date, unit", { count: "exact" }).gte("report_date", sinceDate).order("report_date", { ascending: true }).order("id", { ascending: true }).range(s, e)),
    loadSharedPublication(),
  ]);

  if (priceRows.length === 0) return [];

  const productMetaByKey = new Map<string, any>();
  for (const p of productRows) {
    productMetaByKey.set(productSeriesKey(p), p);
  }

  const pricesByKey = new Map<string, any[]>();
  for (const row of priceRows) {
    const key = productSeriesKey(row);
    if (!pricesByKey.has(key)) pricesByKey.set(key, []);
    pricesByKey.get(key)!.push(row);
  }

  const products: any[] = [];

  for (const rows of pricesByKey.values()) {
    if (rows.length < 2) continue;

    const baseName = rows[0].product_name;
    const baseVariant = rows[0].product_variant || "";
    const baseOrigin = rows[0].origin || "";

    const normalizedUnit = normalizeSeriesUnit(rows[rows.length - 1]);
    const metaRow = productMetaByKey.get(
      [baseName, baseVariant, baseOrigin, normalizedUnit].join("|"));

    const category = metaRow?.category || rows[0].product_category || "Other";
    const description = metaRow?.description || `${baseName} is a tracked commodity in the NCR agri-fishery market.`;
    const image = metaRow?.image_url || DEFAULT_PRODUCT_IMAGE;

    const currentPrice = rows[rows.length - 1].price_index;
    const unit = normalizedUnit;
    const prevIdx = Math.max(0, rows.length - 8);
    const previousPrice = rows[prevIdx].price_index;

    let allForecastRows: any[] = [];
    if (metaRow) {
      allForecastRows = predsByProductId.get(metaRow.id) || [];
    }

    const lastActualDate = String(rows[rows.length - 1].report_date).split("T")[0];
    const savedProduct = forecastRun?.metrics?.forecast_products?.[metaRow?.id];
    const vintage = publishedModelVintage(savedProduct, forecastRun, allForecastRows, lastActualDate, now);
    const { origin: forecastOriginDate, availability: forecastAvailability, daily: savedDaily } = vintage;
    const forecastSource = forecastAvailability === "unavailable" ? "trend_fallback" : "model";
    const forecastDays = forecastAvailability === "current" ? savedDaily : [];
    const predictedPrice = forecastDays.length ? meanFirstWeek(forecastDays, currentPrice) : null;
    const changePct = predictedPrice == null || currentPrice === 0 ? 0 : ((predictedPrice - currentPrice) / currentPrice) * 100;
    const sentiment = forecastAvailability !== "current"
      ? "Neutral"
      : changePct > 1 ? "Bullish" : changePct < -1 ? "Bearish" : "Neutral";
    const sparklineData = rows.slice(-7).map((r: any) => ({ value: r.price_index }));

    const periodPredictions: SavedPeriodPrediction[] = (forecastDays.length
      ? publishedPeriodRows(allForecastRows, forecastOriginDate) : [])
      .map(row => ({
        date: String(row.prediction_date).split("T")[0],
        predicted_price: Number(row.predicted_price),
        forecast_horizon: row.forecast_horizon,
        target_period_start: String(row.target_period_start).split("T")[0],
        target_period_end: String(row.target_period_end).split("T")[0],
        forecast_step: Number(row.forecast_step),
        covered_days: Number(row.covered_days),
        period_days: Number(row.period_days),
        confidence_score: row.confidence_score == null ? null : Number(row.confidence_score),
        confidence_level: row.confidence_level,
      }));
    const forecastData = buildForecastSequenceData(rows, forecastDays,
      forecastAvailability === "current" ? forecastOriginDate : lastActualDate, periodPredictions);
    const volume = `${(rows.length * 150).toLocaleString()} ${unit}`;

    const dailyForecast: any[] = [];
    for (let i = 0; i < forecastDays.length; i++) {
      const p = forecastDays[i];
      const reasoning = "Price forecast from historical price patterns.";

      dailyForecast.push({
        date: p.date,
        predicted_price: p.predicted_price,
        reasoning,
      });
    }

    products.push({
      id: metaRow ? metaRow.id : slugify(`${baseName} ${baseVariant} ${baseOrigin} ${unit}`),
      name: baseName,
      description,
      category,
      image,
      variant: baseVariant,
      origin: baseOrigin,
      currentPrice,
      predictedPrice,
      previousPrice,
      volume,
      unit,
      sentiment,
      sparklineData,
      forecastData,
      dailyForecast,
      forecastSource,
      forecastOriginDate: forecastOriginDate || undefined,
      forecastAvailability,
      forecastModelRunId: forecastSource === "model" ? forecastRun?.model_run_id : undefined,
      lastActualDate,
    });
  }

  return products.sort((a: any, b: any) => a.name.localeCompare(b.name));
}

const dashboardProductsCache = new MemoryCache<any[]>(300_000, 600_000);

async function handleDashboardProducts() {
  const cached = await dashboardProductsCache.getOrFetch(async () => {
    const lookback = new Date();
    lookback.setDate(lookback.getDate() - 60);
    const [summary, publication] = await Promise.all([
      getSupabase().rpc("dashboard_product_summary", {
        p_since_date: lookback.toISOString().split("T")[0],
      }),
      loadSharedPublication().catch(() => null),
    ]);
    const { data, error } = summary;

    // Keep the original heavier observed-price fallback only for an unavailable
    // RPC. A missing model publication is a successful observed-only response.
    if (error || !data || !Array.isArray(data.rows) || data.requires_legacy) {
      const legacyProducts = (await handleProducts()) as any[];
      return legacyProducts.map(({ id, name, category, image, variant, origin, currentPrice, unit, dailyForecast,
        forecastAvailability, forecastSource, forecastOriginDate, forecastModelRunId, lastActualDate }: any) => {
        const first = forecastAvailability === "current" ? dailyForecast[0] : null;
        return { id, name, category, image, variant, origin, currentPrice, unit, lastActualDate,
          forecastAvailability, forecastSource, forecastOriginDate, forecastModelRunId,
          predictedPrice: first?.predicted_price ?? null, forecastDate: first?.date ?? null };
      });
    }

    const now = new Date();
    const run = publication?.forecastRun;
    return mapDashboardSummary(data.rows, {
      slugify,
      defaultImage: DEFAULT_PRODUCT_IMAGE,
      publicationFor(id, lastActualDate): DashboardPublication {
        if (!run) return noDashboardPublication;
        const vintage = publishedModelVintage(run.metrics?.forecast_products?.[id], run,
          publication?.predsByProductId.get(id) ?? [], lastActualDate, now);
        if (vintage.availability === "unavailable") return noDashboardPublication;
        const first = vintage.availability === "current" ? vintage.daily[0] : null;
        return {
          forecastAvailability: vintage.availability,
          forecastSource: "model",
          forecastOriginDate: vintage.origin,
          forecastModelRunId: run.model_run_id,
          predictedPrice: first?.predicted_price ?? null,
          forecastDate: first?.date ?? null,
        };
      },
    });
  });

  const today = manilaIssueDay(new Date());
  return cached.map(row => row.forecastAvailability === "current" && row.forecastOriginDate < today
    ? { ...row, forecastAvailability: "stale", forecastDate: null, predictedPrice: null }
    : row);
}

// About receives only two scalar counts, never a dashboard quote or run metrics.
const aboutCountsCache = new MemoryCache<{ catalogProductCount: number | null; forecastRowCount: number | null }>(60_000, 0);

function exactNonnegativeCount(value: unknown): number | null {
  return typeof value === "number" && Number.isSafeInteger(value) && value >= 0 ? value : null;
}

async function handleAboutCounts(request: Request, responseHeaders: HeadersInit): Promise<Response> {
  const headers = new Headers(responseHeaders);
  headers.set("Cache-Control", "no-store, max-age=0");
  if (request.method !== "HEAD") {
    headers.set("Allow", "HEAD");
    return new Response(null, { status: 405, headers });
  }

  try {
    const counts = await aboutCountsCache.getOrFetch(async () => {
      const db = getSupabase();
      const signal = AbortSignal.timeout(4_000);
      const [catalog, run] = await Promise.allSettled([
        (async () => await db.from("products").select("id", { count: "exact", head: true }).abortSignal(signal))(),
        (async () => await db.from("forecast_runs").select("row_count")
          .order("generated_at", { ascending: false }).order("id", { ascending: false })
          .limit(1).abortSignal(signal).maybeSingle())(),
      ]);
      const catalogProductCount = catalog.status === "fulfilled" && !catalog.value.error && catalog.value.data === null
        ? exactNonnegativeCount(catalog.value.count) : null;
      const forecastRowCount = run.status === "fulfilled" && !run.value.error
        ? exactNonnegativeCount(run.value.data?.row_count) : null;
      if (catalogProductCount === null && forecastRowCount === null) throw new Error("About counts unavailable");
      return { catalogProductCount, forecastRowCount };
    });
    if (counts.catalogProductCount !== null) {
      headers.set("X-Foodcast-Catalog-Product-Count", String(counts.catalogProductCount));
    }
    if (counts.forecastRowCount !== null) {
      headers.set("X-Foodcast-Forecast-Row-Count", String(counts.forecastRowCount));
    }
    return new Response(null, { status: 200, headers });
  } catch {
    return new Response(null, { status: 503, headers });
  }
}

// ── Router ───────────────────────────────────────────────
serve(async (req) => {
  const url = new URL(req.url);
  // The Edge router receives /<function>/<route>; direct gateway-form requests include /functions/v1.
  // Only those two full shapes are allowed. Never dispatch by an arbitrary suffix.
  const path = /^\/(?:functions\/v1\/)?foodcast-v2\/(products|dashboard-products|about-counts)$/.exec(url.pathname)?.[1];
  if (!path) {
    return new Response(null, { status: 404, headers: { ...corsHeaders, "Cache-Control": "no-store" } });
  }
  // Handle CORS preflight
  if (req.method === "OPTIONS") {
    return new Response("ok", { headers: corsHeaders })
  }

  // Rate Limiting Protection (120 req/min per IP)
  const clientIp = req.headers.get("x-forwarded-for")?.split(",")[0]?.trim()
    || req.headers.get("cf-connecting-ip")
    || req.headers.get("x-real-ip")
    || "unknown";
  const rateLimit = checkRateLimit(clientIp);
  const rateLimitHeaders = {
    "X-RateLimit-Limit": String(rateLimit.limit),
    "X-RateLimit-Remaining": String(rateLimit.remaining),
    "X-RateLimit-Reset": String(rateLimit.resetSeconds),
  };

  if (!rateLimit.allowed) {
    return new Response(JSON.stringify({ error: "Too many requests. Please slow down." }), {
      status: 429,
      headers: {
        ...corsHeaders,
        "Content-Type": "application/json",
        "Retry-After": String(rateLimit.resetSeconds),
        ...rateLimitHeaders,
      },
    });
  }

  try {
    if (path === "about-counts") return await handleAboutCounts(req, { ...corsHeaders, ...rateLimitHeaders });
    if (req.method !== "GET") {
      return new Response(null, { status: 405, headers: { ...corsHeaders, Allow: "GET", "Cache-Control": "no-store" } });
    }
    const result = path === "products" ? await handleProducts(url) : await handleDashboardProducts();
    return new Response(JSON.stringify(result), {
      headers: {
        ...corsHeaders,
        "Content-Type": "application/json",
        "Cache-Control": "no-store, max-age=0",
        ...rateLimitHeaders,
      },
      status: 200,
    })
  } catch (error: any) {
    const status = statusForError(error)
    console.error("Dated publication read failed", status)
    return new Response(JSON.stringify({ error: "Dated publication unavailable" }), {
      headers: { ...corsHeaders, "Content-Type": "application/json", ...rateLimitHeaders },
      status,
    })
  }
})
