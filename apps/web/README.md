# `@daymark/web`

Next.js 15 (App Router) + React 19 + Tailwind 4 frontend for Daymark.

## Stack

- **Next.js 15** — App Router, `output: 'standalone'` for Docker deploys
- **React 19** — Server Components by default
- **TypeScript 5** — strict mode
- **Tailwind 4** — CSS-first via `@tailwindcss/postcss`

## Scripts

Run from the monorepo root with pnpm filters:

```bash
pnpm --filter @daymark/web dev     # next dev on http://localhost:3000
pnpm --filter @daymark/web build   # next build (standalone output)
pnpm --filter @daymark/web start   # next start
pnpm --filter @daymark/web lint    # next lint
```

Or from this directory: `pnpm dev`, `pnpm build`, `pnpm start`, `pnpm lint`.

## Layout

```
apps/web/
├── app/
│   ├── api/
│   │   └── health/route.ts    # GET /api/health → { status: 'ok' }
│   ├── globals.css            # @import "tailwindcss";
│   ├── layout.tsx             # Root layout (<html lang="es">)
│   └── page.tsx               # Landing: <h1>Daymark</h1>
├── next.config.mjs            # output: 'standalone', outputFileTracingRoot → monorepo root
├── postcss.config.mjs         # @tailwindcss/postcss plugin
├── tsconfig.json              # Next.js defaults + paths
└── package.json               # @daymark/web
```

## Notes

- `outputFileTracingRoot` points at the monorepo root (two levels up) so pnpm
  workspace files are traced correctly in standalone builds.
- The `/api/health` route is `force-dynamic` so container healthchecks reflect
  the live runtime state.
- Global `.gitignore` already excludes `.next/` and `build/`; the local
  `.gitignore` also excludes `out/` and the generated `next-env.d.ts`.
