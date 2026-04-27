// ChallengeList — the per-challenge cards section on the home page.
//
// Pure presentational. Renders the array as the BE returns it (the BE
// already orders by status: active → completed → abandoned, with the
// canonical streak / end_date secondary sort per the locked rule in
// `apps/api/daymark_api/services/landing.py:_ordering`). The FE does NOT
// re-sort.
//
// Empty state is delegated to <EmptyChallengesState /> so the visual
// treatment of "you haven't started yet" stays in one place — and so the
// CTA copy / target route is easy to evolve without touching this file.
//
// Sparkline data (Batch 4): the global heatmap is forwarded to each card so
// the card can slice it to its own window. We keep this fan-out at the list
// level — instead of having each card re-derive a per-challenge view from a
// store — because the landing payload arrives as one envelope and the data
// flow is already top-down through props.

import { EmptyChallengesState } from '@/components/landing/EmptyChallengesState';
import { LandingChallengeCard } from '@/components/landing/LandingChallengeCard';
import type {
  ChallengeCard as ChallengeCardData,
  HeatmapCell,
} from '@/lib/schemas/landing';

type Props = {
  challenges: ReadonlyArray<ChallengeCardData>;
  /**
   * Optional global heatmap. When provided, each card derives its own
   * sparkline series from this list. Optional so existing callers that
   * only want the cards (no sparkline) continue to work without breakage.
   */
  heatmap?: ReadonlyArray<HeatmapCell>;
};

export function ChallengeList({ challenges, heatmap }: Props) {
  if (challenges.length === 0) {
    return <EmptyChallengesState />;
  }

  return (
    <section
      aria-label="Your challenges"
      className="grid grid-cols-1 gap-4 md:grid-cols-2"
    >
      {challenges.map((challenge) => (
        <LandingChallengeCard
          key={challenge.id}
          challenge={challenge}
          heatmap={heatmap}
        />
      ))}
    </section>
  );
}
