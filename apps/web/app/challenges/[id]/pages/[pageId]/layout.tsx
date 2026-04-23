// /challenges/[id]/pages/[pageId] segment layout (M4 Phase 5, task 5.6).
//
// SSR title fallback. The detail page bumps `document.title` at runtime once
// the PageInstanceRead resolves so the browser tab reflects the actual day
// and display_date.

import type { Metadata } from 'next';
import type { ReactNode } from 'react';

export const metadata: Metadata = {
  title: 'Page · Daymark',
  description: 'Edit entries for a single day.',
};

export default function PageDetailSegmentLayout({
  children,
}: {
  children: ReactNode;
}) {
  return children;
}
