// AppShell — the single top-level chrome the app renders on every route.
//
// Responsibilities (Phase 2 scope — purposefully minimal):
//   - Provide a sticky top nav with the two canonical sections ("Habits" and
//     "Challenges"). Rendering via next/link so navigation is client-side.
//   - Wrap children in a <main> element with page padding + max-width. The
//     individual pages decide their own inner grids; AppShell only owns
//     chrome + spacing.
//
// Why a component, not a layout.tsx: some future flows (e.g. print preview,
// auth/onboarding) will want to render WITHOUT the shell. Keeping the shell
// as an opt-in component rather than a route segment layout keeps that door
// open without refactoring the tree.
//
// Accessibility: the <nav> has an explicit aria-label and uses semantic
// <ul>/<li> anchors. Active link highlighting is intentionally NOT done here
// — Phase 6 adds it once we care.

import Link from 'next/link';
import type { ReactNode } from 'react';

export function AppShell({ children }: { children: ReactNode }) {
  return (
    <div className="min-h-screen bg-background text-foreground">
      <header className="sticky top-0 z-40 border-b bg-background/80 backdrop-blur-sm">
        <div className="mx-auto flex h-14 max-w-5xl items-center justify-between px-4">
          <Link
            href="/habits"
            className="font-heading text-base font-semibold tracking-tight"
          >
            Daymark
          </Link>
          <nav aria-label="Primary">
            <ul className="flex items-center gap-4 text-sm">
              <li>
                <Link
                  href="/habits"
                  className="rounded px-2 py-1 hover:bg-muted"
                >
                  Habits
                </Link>
              </li>
              <li>
                <Link
                  href="/challenges"
                  className="rounded px-2 py-1 hover:bg-muted"
                >
                  Challenges
                </Link>
              </li>
            </ul>
          </nav>
        </div>
      </header>
      <main className="mx-auto max-w-5xl px-4 py-8">{children}</main>
    </div>
  );
}
