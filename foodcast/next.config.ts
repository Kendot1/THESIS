import type { NextConfig } from "next";

const nextConfig = (phase: string): NextConfig => ({
  // Never let a development server replace a running production build's assets.
  distDir: process.env.FOODCAST_LOCAL_RESEARCH === "rolling-research"
    ? ".next-rolling-research"
    : phase === "phase-development-server" ? ".next-development" : ".next",
  reactCompiler: true,
  outputFileTracingIncludes: {
    '/api/forecast/confidence': ['./artifacts/picp/**/*'],
    '/api/forecast/backtest': ['./artifacts/accuracy/saved_predictions.csv'],
    '/*': ['./artifacts/accuracy/saved_predictions.csv'],
  },
  experimental: {
    // Next's dev HMR cache rewraps a bodyless HEAD reply in an empty stream.
    // Keep normal deployment caching and the About header-only read unchanged.
    ...(phase === "phase-development-server" ? { serverComponentsHmrCache: false } : {}),
    optimizePackageImports: ["lucide-react", "recharts", "@base-ui/react"],
  },
  images: {
    dangerouslyAllowSVG: true,
    remotePatterns: [
      {
        protocol: "https",
        hostname: "pub-86f4b5249e5c4021bb05d46908eeb094.r2.dev",
        port: "",
        pathname: "/**",
      },
      {
        protocol: "https",
        hostname: "**",
      },
      {
        protocol: "http",
        hostname: "**",
      },
    ],
  },
});

export default nextConfig;
