"use client";
import { useEffect, useState } from "react";
import useSWR from "swr";
import { manilaToday } from "./rolling-periods";
import { fetchProducts, fetchNews, filterDisplayableProducts, isPriceImpactNews, Product, NewsArticle, DashboardProduct, ForecastStatus } from "./data";

const LOCAL_CACHE_PREFIX = "foodcast_cache_";

function getSyncCache<T>(key: string): T | undefined {
  if (typeof window !== "undefined") {
    try {
      const cached = localStorage.getItem(LOCAL_CACHE_PREFIX + key);
      if (cached) {
        const parsed = JSON.parse(cached);
        if (parsed.expiry > Date.now()) {
          return parsed.data as T;
        }
      }
    } catch (e) {
      // Ignore errors (e.g., quota exceeded, privacy mode)
    }
  }
  return undefined;
}

function displayableCache(cached: Product[] | undefined) {
  return cached ? filterDisplayableProducts(cached) : undefined;
}

export function useProducts(fallbackData?: Product[]) {
  return useSWR<Product[]>("supabase_products_v7_dated_publication", fetchProducts, {
    revalidateOnFocus: false,
    revalidateIfStale: false,
    // Static pages may still contain the previous API contract or stripped
    // chart arrays. Hydrate with the versioned full-product cache on mount.
    revalidateOnMount: true,
    // The recheck can bypass the quote cache only when a publication is stale.
    refreshInterval: 60_000,
    refreshWhenHidden: false,
    refreshWhenOffline: false,
    dedupingInterval: 60_000,
    // Server fallbacks come from fetchProducts (already filtered before heavy
    // arrays are stripped). Raw browser caches must pass the same display rule.
    fallbackData: fallbackData || displayableCache(getSyncCache<Product[]>("products")),
  });
}

async function fetchDashboardProducts(): Promise<DashboardProduct[]> {
  const response = await fetch("/api/dashboard/products");
  if (!response.ok) throw new Error("Failed to fetch dashboard products");
  return response.json();
}

export function useDashboardProducts(fallbackData: DashboardProduct[]) {
  return useSWR<DashboardProduct[]>("dashboard_products_v3_dated_publication", fetchDashboardProducts, {
    // Never seed the full-product cache with summaries: detail pages need history.
    fallbackData,
    // ISR exposes recorded values only; admit a forecast from a separate fresh read.
    revalidateOnMount: true,
    revalidateOnFocus: true,
    revalidateIfStale: fallbackData.length === 0,
    refreshInterval: 60 * 1000,
    dedupingInterval: 10 * 1000,
  });
}

async function fetchForecastStatus(): Promise<ForecastStatus | null> {
  const response = await fetch("/api/forecast/status", { cache: "no-store" });
  if (!response.ok) throw new Error("Failed to fetch forecast status");
  return response.json();
}

export function useForecastStatus(fallbackData?: ForecastStatus | null) {
  return useSWR<ForecastStatus | null>("forecast_status_v1", fetchForecastStatus, {
    fallbackData,
    revalidateOnFocus: true,
    refreshInterval: 60_000,
    dedupingInterval: 30_000,
    shouldRetryOnError: true,
    errorRetryInterval: 30_000,
  });
}

export function useClock(interval = 60_000) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), interval);
    return () => window.clearInterval(timer);
  }, [interval]);
  return now;
}

/** A cached server/ISR render may show recorded prices, never a live forecast.
 * Recheck at the actual Manila cutoff and when a suspended tab becomes visible. */
export function usePublicationClock(): Date | null {
  const [now, setNow] = useState<Date | null>(null);
  useEffect(() => {
    let timer: number;
    const update = () => {
      const current = new Date();
      setNow(current);
      const nextMidnight = Date.parse(manilaToday(current) + "T16:00:00Z");
      window.clearTimeout(timer);
      timer = window.setTimeout(update, Math.min(60_000, Math.max(1, nextMidnight - current.getTime())));
    };
    update();
    window.addEventListener("focus", update);
    document.addEventListener("visibilitychange", update);
    return () => {
      window.clearTimeout(timer);
      window.removeEventListener("focus", update);
      document.removeEventListener("visibilitychange", update);
    };
  }, []);
  return now;
}

export function useNews(limit = 10, fallbackData?: NewsArticle[]) {
  const cachedNews = fallbackData || getSyncCache<NewsArticle[]>(`news?limit=${limit}`);
  const result = useSWR<NewsArticle[]>(`supabase_news_${limit}`, () => fetchNews(limit), {
    revalidateOnFocus: true,
    revalidateOnMount: true,
    refreshInterval: 60_000,
    revalidateIfStale: true,
    dedupingInterval: 10_000,
    fallbackData: cachedNews?.filter(isPriceImpactNews),
  });
  return { ...result, data: result.data?.filter(isPriceImpactNews) };
}

import { fetchTrendingInteractions } from "./data";

export function useTrendingInteractions() {
  return useSWR<Record<string, number>>("trending_interactions", fetchTrendingInteractions, {
    revalidateOnFocus: false,
    dedupingInterval: 60 * 1000, // 1 minute dedup for trending views
  });
}
