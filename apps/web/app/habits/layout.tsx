// /habits segment layout (Phase 6, task 6.5 — a11y/meta polish).
//
// Purpose: export segment-level metadata. Next 15 App Router merges nested
// metadata into the root, so this layout bolts a proper <title> onto every
// /habits* route. The page itself is a client component and therefore cannot
// export `metadata` directly, so the layout carries it.
//
// NotFound + specific detail titles live on the detail segment
// (app/habits/[id]/layout.tsx). We don't duplicate them here.

import type { Metadata } from 'next';
import type { ReactNode } from 'react';

export const metadata: Metadata = {
  title: 'Habits · Daymark',
  description: 'Your printable habit tracker templates.',
};

export default function HabitsSegmentLayout({
  children,
}: {
  children: ReactNode;
}) {
  return children;
}
