import type { NextConfig } from "next";

const apiInternalUrl = process.env.API_INTERNAL_URL;

const nextConfig: NextConfig = {
  output: "standalone",
  reactStrictMode: true,
  async rewrites() {
    // When deployed on Vercel + Render, proxying /backend/* -> Render keeps session cookies same-origin!
    if (!apiInternalUrl) return [];
    const base = apiInternalUrl.replace(/\/+$/, "");
    return [
      {
        source: "/backend/:path*",
        destination: `${base}/:path*`,
      },
    ];
  },
};

export default nextConfig;
