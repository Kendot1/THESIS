import About from "../client/About";
import { fetchAboutCounts } from "../lib/about-counts.server";

// Avoid a cached server response or a build-time request to the provider.
export const dynamic = "force-dynamic";

export default async function AboutPage() {
  const { catalogProductCount, forecastRowCount } = await fetchAboutCounts();
  return <About catalogProductCount={catalogProductCount} forecastRowCount={forecastRowCount} />;
}
