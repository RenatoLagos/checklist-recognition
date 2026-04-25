// Playwright config for apps/web — minimal harness per ADR-036 (chromium-only).
//
// Why these settings:
//   - testDir './e2e' keeps Vitest unit tests (colocated under src) and
//     Playwright E2E specs from clobbering each other's discovery globs.
//   - One project, Desktop Chrome. Firefox/webkit are gated until we have a
//     coverage budget that justifies CI cost.
//   - webServer auto-boots `pnpm dev`. Local dev reuses an already-running
//     server (fast iteration); CI gets a cold boot. 120s timeout because
//     Next 15 cold compile from a fresh `.next/` is slow (~30-60s observed).
//   - trace 'on-first-retry' keeps default runs cheap; failure forensics
//     stays available without us paying for it on every green run.
//   - forbidOnly + workers=1 in CI is standard hygiene to keep the suite
//     deterministic and prevent accidental .only() commits.

import { defineConfig, devices } from '@playwright/test';

export default defineConfig({
  testDir: './e2e',
  timeout: 30_000,
  expect: { timeout: 5_000 },
  fullyParallel: true,
  forbidOnly: !!process.env.CI,
  retries: process.env.CI ? 1 : 0,
  workers: process.env.CI ? 1 : undefined,
  reporter: process.env.CI ? [['html'], ['list']] : 'list',
  use: {
    baseURL: 'http://localhost:3000',
    trace: 'on-first-retry',
    screenshot: 'only-on-failure',
  },
  projects: [
    { name: 'chromium', use: { ...devices['Desktop Chrome'] } },
  ],
  webServer: {
    command: 'pnpm dev',
    port: 3000,
    reuseExistingServer: !process.env.CI,
    timeout: 120_000,
  },
});
