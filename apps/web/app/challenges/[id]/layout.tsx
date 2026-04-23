// /challenges/[id] segment layout (Phase 6, task 6.5 — a11y/meta polish).
//
// Carries the SSR title fallback. The detail page bumps document.title at
// runtime once the ChallengeRead resolves so the browser tab reflects the
// actual challenge name.

import type { Metadata } from 'next';
import type { ReactNode } from 'react';

export const metadata: Metadata = {
  title: 'Challenge · Daymark',
  description: 'Edit a habit challenge.',
};

export default function ChallengeDetailSegmentLayout({
  children,
}: {
  children: ReactNode;
}) {
  return children;
}
