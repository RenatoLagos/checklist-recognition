// /challenges/[id]/pages segment layout (M4 Phase 5, task 5.6).
//
// Carries the SSR title fallback for the pages list. The list page bumps
// `document.title` at runtime once the ChallengeRead resolves so the browser
// tab reflects the actual challenge name.

import type { Metadata } from 'next';
import type { ReactNode } from 'react';

export const metadata: Metadata = {
  title: 'Pages · Daymark',
  description: 'Per-day page instances for a challenge.',
};

export default function ChallengePagesSegmentLayout({
  children,
}: {
  children: ReactNode;
}) {
  return children;
}
