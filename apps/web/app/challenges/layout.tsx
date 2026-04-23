// /challenges segment layout (Phase 6, task 6.5 — a11y/meta polish).
//
// Mirror of app/habits/layout.tsx. Carries segment-level metadata because the
// /challenges page is a client component and cannot export `metadata` itself.

import type { Metadata } from 'next';
import type { ReactNode } from 'react';

export const metadata: Metadata = {
  title: 'Challenges · Daymark',
  description: 'Track multi-day habit challenges.',
};

export default function ChallengesSegmentLayout({
  children,
}: {
  children: ReactNode;
}) {
  return children;
}
