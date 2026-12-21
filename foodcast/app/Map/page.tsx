import MapClient from "../client/Map";
import { ncrMarkets } from "../lib/markets";

export const revalidate = 3600; // ISR revalidation (1 hour)

export const metadata = {
  title: "Market Map | FOODCAST",
  description: "Interactive map of NCR wet markets tracking agricultural commodities and fish prices.",
};

export default function MapPage() {
  // The curated locations do not depend on a product publication.
  return <MapClient initialMarkets={[...ncrMarkets]} />;
}
