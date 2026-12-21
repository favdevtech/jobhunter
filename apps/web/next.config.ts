import type { NextConfig } from "next";

// The browser talks only to this origin. /api/v1 is proxied to the FastAPI service, so the
// session cookie stays first-party and no CORS configuration is needed.
const apiUrl = process.env.API_URL ?? "http://127.0.0.1:8000";

const nextConfig: NextConfig = {
  async rewrites() {
    return [{ source: "/api/v1/:path*", destination: `${apiUrl}/api/v1/:path*` }];
  },
};

export default nextConfig;
