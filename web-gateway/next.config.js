/** @type {import('next').NextConfig} */
const nextConfig = {
  reactStrictMode: true,
  // Keep every server-only secret server-side. Never prefix these with NEXT_PUBLIC_.
  env: {
    RENDER_PROXY_URL: process.env.RENDER_PROXY_URL || ''
  }
};
module.exports = nextConfig;
