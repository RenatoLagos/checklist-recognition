import path from 'node:path';
import { fileURLToPath } from 'node:url';

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);

// Monorepo root is two levels up from apps/web/.
// Setting outputFileTracingRoot avoids Next.js warnings and miscalculated
// trace roots when building from a pnpm workspace.
const monorepoRoot = path.resolve(__dirname, '..', '..');

// Same-origin API proxy target. Server-only — never expose to the browser.
// In compose the `web` container has API_URL_INTERNAL=http://api:8000.
// Default to localhost:8000 so `next dev` on the host also works without
// docker.
const API_URL_INTERNAL = process.env.API_URL_INTERNAL ?? 'http://localhost:8000';

/** @type {import('next').NextConfig} */
const nextConfig = {
  output: 'standalone',
  outputFileTracingRoot: monorepoRoot,
  reactStrictMode: true,
  // Moved from experimental.typedRoutes in Next 15.5+.
  typedRoutes: true,
  async rewrites() {
    // The browser ALWAYS hits same-origin /api/v1/*. Next.js forwards the
    // request server-side to the api container. This gives us:
    //   - no CORS (everything is same-origin from the browser's POV)
    //   - the api hostname never appears in browser bundles
    //   - local dev and prod behave identically
    return [
      {
        source: '/api/v1/:path*',
        destination: `${API_URL_INTERNAL}/api/v1/:path*`,
      },
    ];
  },
};

export default nextConfig;
