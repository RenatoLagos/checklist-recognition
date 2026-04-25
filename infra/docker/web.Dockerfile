# syntax=docker/dockerfile:1.7
#
# Daymark Web — Next.js 15 (standalone output).
#
# Build context: repository root (see docker-compose.yml → web.build.context = ../..).
# All COPY paths below are therefore relative to the repo root.
#
# Multi-stage layout:
#   - deps    : install pnpm + workspace deps (cached on manifests + lockfile only).
#   - builder : copies source and runs `pnpm --filter @daymark/web build` with
#               `output: 'standalone'` enabled in next.config.mjs.
#   - runtime : minimal image carrying only `.next/standalone`, `.next/static`,
#               and `public/` (if it exists).
#
# NOTE: The first build in a fresh clone may not find `pnpm-lock.yaml`; we
# therefore use `pnpm install` (not `--frozen-lockfile`) so the image builds
# regardless. Once a lockfile is committed, consider tightening to
# `--frozen-lockfile` for reproducible production builds.

ARG NODE_VERSION=20-alpine

# ---------- Stage 1: deps ----------
FROM node:${NODE_VERSION} AS deps

ENV PNPM_HOME=/pnpm \
    PATH=/pnpm:$PATH \
    COREPACK_ENABLE_DOWNLOAD_PROMPT=0

# Enable pnpm via corepack. Version is pinned to match root package.json
# (`packageManager: pnpm@9.15.0`).
RUN corepack enable \
 && corepack prepare pnpm@9.15.0 --activate

WORKDIR /repo

# Copy only the files needed for dependency resolution so this layer is cached
# across source-only changes.
COPY package.json pnpm-workspace.yaml ./
COPY apps/web/package.json ./apps/web/package.json

# Lockfile is optional — tolerated absence on greenfield builds.
# (Dockerfile COPY requires the file to exist; the build context's .dockerignore
# must NOT ignore pnpm-lock.yaml, and the no-lockfile case is handled by the
# conditional `pnpm install` below, which pnpm will run fine either way.)
COPY pnpm-lock.yaml* ./

# Install only the workspace deps needed for @daymark/web. We rely on pnpm's
# workspace awareness: --filter hoists the right subset.
RUN --mount=type=cache,id=pnpm,target=/pnpm/store \
    pnpm install --filter @daymark/web...

# ---------- Stage 2: builder ----------
FROM node:${NODE_VERSION} AS builder

# Next.js bakes the destinations declared in next.config.mjs `rewrites()` into
# the server at BUILD time. For the same-origin /api/v1/* → api-container
# proxy (see apps/web/next.config.mjs) we must therefore have the target URL
# available while `next build` runs. Compose passes the host-internal DNS
# name via `--build-arg` (see docker-compose.yml web.build.args).
ARG API_URL_INTERNAL=http://api:8000
ENV API_URL_INTERNAL=${API_URL_INTERNAL}

ENV PNPM_HOME=/pnpm \
    PATH=/pnpm:$PATH \
    NEXT_TELEMETRY_DISABLED=1 \
    COREPACK_ENABLE_DOWNLOAD_PROMPT=0

RUN corepack enable \
 && corepack prepare pnpm@9.15.0 --activate

WORKDIR /repo

# Reuse resolved node_modules from the deps stage.
COPY --from=deps /repo/node_modules ./node_modules
COPY --from=deps /repo/apps/web/node_modules ./apps/web/node_modules

# Copy manifests (the build needs them) and source.
COPY package.json pnpm-workspace.yaml ./
COPY pnpm-lock.yaml* ./
COPY apps/web ./apps/web

# Build producing .next/standalone (configured in apps/web/next.config.mjs).
RUN pnpm --filter @daymark/web build

# ---------- Stage 3: runtime ----------
FROM node:${NODE_VERSION} AS runtime

ENV NODE_ENV=production \
    NEXT_TELEMETRY_DISABLED=1 \
    PORT=3000 \
    HOSTNAME=0.0.0.0

# wget is in alpine base — used by HEALTHCHECK below.
# Non-root user. `node` user (UID 1000) ships with the node:alpine image.
WORKDIR /app

# Next.js `output: 'standalone'` produces a self-contained server under
# .next/standalone, including a copy of node_modules. It must be rooted at the
# MONOREPO ROOT (because `outputFileTracingRoot` in next.config.mjs points
# two levels up from apps/web). So we copy the whole standalone tree into /app
# and launch `node apps/web/server.js`.
COPY --from=builder --chown=node:node /repo/apps/web/.next/standalone ./
COPY --from=builder --chown=node:node /repo/apps/web/.next/static ./apps/web/.next/static

# apps/web/package.json is useful for runtime tooling / version inspection and
# is tiny — copy it over.
COPY --from=builder --chown=node:node /repo/apps/web/package.json ./apps/web/package.json

# Static assets — public/pdf-previews/{default,corporate,elegant}.png are
# served as <Image src="/pdf-previews/X.png"> by PdfVariantPickerDialog
# (next/image). Next.js serves files under public/ at the URL root, but
# only when they are in the runtime image — without this COPY, requests
# to /pdf-previews/*.png return 404 and the picker modal shows broken
# image icons.
COPY --from=builder --chown=node:node /repo/apps/web/public ./apps/web/public

USER node

EXPOSE 3000

# The web app exposes /api/health (see apps/web/app/api/health/route.ts).
HEALTHCHECK --interval=10s --timeout=5s --start-period=20s --retries=5 \
    CMD wget --spider -q http://127.0.0.1:3000/api/health || exit 1

CMD ["node", "apps/web/server.js"]
