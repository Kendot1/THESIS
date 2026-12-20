import About from "../client/About";
import { fetchDashboardProducts, fetchForecastStatus } from "../lib/data";
import { withModelCapability } from "../lib/model-quality";
import capabilitySnapshot from "../lib/model-quality.json";

export const revalidate = 60;

export default async function AboutPage() {
  const [trackedProductCount, rawForecastStatus] = await Promise.all([
    fetchDashboardProducts().then(products => products.length).catch(() => null),
    fetchForecastStatus().catch(() => null),
  ]);
  const forecastStatus = withModelCapability(rawForecastStatus, capabilitySnapshot);
  // The About page never renders product quotes. Do not include them in ISR props.
  return <About trackedProductCount={trackedProductCount} initialForecastStatus={forecastStatus} />;
}
