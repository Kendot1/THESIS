import { fetchProducts, observedProductSnapshot } from "../lib/data";
import { featuredForecastProducts, forecastDisplay } from "../lib/forecast-display";
import Predict from "../client/Predict";

export const revalidate = 3600; // ISR revalidation (1 hour)

export default async function PredictPage() {
  // Keep the build available during an upstream outage; SWR loads data on mount.
  const products = await fetchProducts().catch(() => undefined);
  if (!products) return <Predict />;

  const now = new Date();
  const daily = new Map(products.map(product => [product.id, forecastDisplay(product, "daily", now)] as const));
  const featuredIds = new Set(featuredForecastProducts(products, daily).map(product => product.id));
  // Cached server markup and serialized props carry only recorded prices.
  // Hydration fetches the separately dated, current publication.
  const optimizedProducts = products.map(observedProductSnapshot).map(product =>
    featuredIds.has(product.id) ? product : { ...product, forecastData: [] });
  return <Predict initialProducts={optimizedProducts} />;
}
