// AppShell — the single top-level chrome the app renders on every route.
//
// Responsibilities (through Phase 4):
//   - Sticky top nav with the two canonical sections ("Habits" and
//     "Challenges"), navigation via next/link (client-side transitions).
//   - Active-link highlighting: the link whose segment prefixes the current
//     URL gets emphasized so the user always knows where they are. Using
//     `startsWith` (not strict equality) so /habits/[id] still highlights
//     "Habits", /challenges/[id] still highlights "Challenges".
//   - Wrap children in <main> with page padding + max-width. Inner grids are
//     owned by the individual pages — AppShell is chrome + spacing only.
//
// Why a component, not a layout.tsx: some future flows (print preview,
// auth/onboarding) will want to render WITHOUT the shell. Keeping it an
// opt-in component keeps that door open without route-segment surgery.
//
// Becomes a client component because `usePathname()` is a client hook. The
// shell is already trivial so the extra client boundary has no perf cost.

'use client';

import Link from 'next/link';
import { usePathname } from 'next/navigation';
import type { ReactNode } from 'react';

import { ScanFab } from '@/components/layout/ScanFab';

type NavLink = { href: string; label: string; match: string };

const NAV_LINKS: NavLink[] = [
  { href: '/habits', label: 'Habits', match: '/habits' },
  { href: '/challenges', label: 'Challenges', match: '/challenges' },
];

function isActive(pathname: string | null, match: string): boolean {
  if (!pathname) return false;
  return pathname === match || pathname.startsWith(`${match}/`);
}

export function AppShell({ children }: { children: ReactNode }) {
  const pathname = usePathname();

  return (
    <div className="min-h-screen bg-background text-foreground">
      <header className="sticky top-0 z-40 border-b bg-background/80 backdrop-blur-sm">
        <div className="mx-auto flex h-14 max-w-5xl items-center justify-between px-4">
          <Link
            href="/"
            className="font-heading text-base font-semibold tracking-tight"
          >
            Daymark
          </Link>
          <nav aria-label="Primary">
            <ul className="flex items-center gap-4 text-sm">
              {NAV_LINKS.map((link) => {
                const active = isActive(pathname, link.match);
                return (
                  <li key={link.href}>
                    <Link
                      href={link.href}
                      aria-current={active ? 'page' : undefined}
                      className={
                        'rounded px-2 py-1 transition-colors ' +
                        (active
                          ? 'bg-muted font-medium text-foreground'
                          : 'text-muted-foreground hover:bg-muted hover:text-foreground')
                      }
                    >
                      {link.label}
                    </Link>
                  </li>
                );
              })}
            </ul>
          </nav>
        </div>
      </header>
      <main className="mx-auto max-w-5xl px-4 py-8">{children}</main>
      {/*
        Global FAB — fixed bottom-right, links to the page-agnostic Quick
        Scan route. Hides itself on /scan to avoid stacking on top of the
        capture UI. See ScanFab.tsx for the rationale.
      */}
      <ScanFab />
    </div>
  );
}
