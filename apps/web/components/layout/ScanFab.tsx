// ScanFab — Floating Action Button that takes the user straight to the
// page-agnostic Quick Scan route (`/scan`).
//
// Why a global FAB:
//   The existing scan wizard lives under
//   `/challenges/[id]/pages/[pageId]/scan` — that means scanning today's
//   page requires drilling into the right challenge first. The Quick
//   Scan UX (Phase 1 follow-up) flips that around: the user opens the
//   app, hits Scan, takes the photo, and the QR resolves the page
//   server-side. The FAB is the entry point for that flow.
//
// Visibility:
//   We render it on every route. The Quick Scan route itself (`/scan`)
//   doesn't need a "go to /scan" button visible while the user is
//   already on /scan — we hide it there to avoid the redundant tap
//   target sitting on top of the actual capture UI. Everywhere else
//   it's shown unconditionally so the user always knows where the
//   camera lives.
//
// Why not a route-segment-level component:
//   Putting this in AppShell keeps the chrome decision in one file
//   (next to the top nav). Hiding-on-/scan is a one-line `usePathname()`
//   check — no need for a `(layout-with-fab)` route group.

'use client';

import Link from 'next/link';
import { usePathname } from 'next/navigation';
import { ScanLine } from 'lucide-react';

const QUICK_SCAN_ROUTE = '/scan';

export function ScanFab() {
  const pathname = usePathname();

  // Hide the FAB on the Quick Scan route itself — the page is already
  // the capture surface, a "go to capture" button on top of it is
  // visual noise. Match exact path AND any nested children (none today,
  // but cheap insurance).
  if (
    pathname === QUICK_SCAN_ROUTE ||
    pathname?.startsWith(`${QUICK_SCAN_ROUTE}/`)
  ) {
    return null;
  }

  return (
    <Link
      href={QUICK_SCAN_ROUTE}
      aria-label="Escanear página"
      data-testid="scan-fab"
      // Fixed position at the bottom-right — out of the way of the top
      // nav and the page content's max-w-5xl column. `safe-area-inset`
      // would be the most polished mobile choice; we're shipping the
      // simple Tailwind version first and can iterate if home-bar
      // overlap becomes a problem.
      className={
        'fixed bottom-6 right-6 z-50 flex h-14 w-14 items-center ' +
        'justify-center rounded-full border border-border bg-primary ' +
        'text-primary-foreground shadow-lg transition-transform ' +
        'hover:scale-105 hover:bg-primary/90 ' +
        'focus-visible:outline-none focus-visible:ring-3 ' +
        'focus-visible:ring-ring/60 active:scale-95'
      }
    >
      <ScanLine className="size-6" aria-hidden />
      <span className="sr-only">Escanear página</span>
    </Link>
  );
}
