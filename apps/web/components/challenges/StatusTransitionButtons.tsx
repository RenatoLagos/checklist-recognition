// StatusTransitionButtons — FSM-driven action surface for a challenge.
//
// Why dedicated buttons instead of a status <select>:
//   The server enforces a strict FSM (active → completed | abandoned; both
//   end states are terminal). A select would let the user PICK invalid
//   transitions and learn about them via a 422 — a bad UX. Buttons only
//   render the moves that are actually legal from the current state, so
//   invalid moves are impossible to trigger in the first place.
//
// Status table (mirrors apps/api/daymark_api/routers/challenges.py):
//   - 'active'    → can transition to 'completed' OR 'abandoned'
//   - 'completed' → terminal (no outgoing edges)
//   - 'abandoned' → terminal (no outgoing edges)
//
// Defense-in-depth: if the server FSM rejects a transition (e.g. someone
// races two "Mark completed" clicks from two tabs), the hook surfaces the
// server's 422 detail via toast. We do NOT swallow — see useUpdateChallenge.

'use client';

import { CheckCircle2, CircleSlash } from 'lucide-react';

import { ChallengeStatusBadge } from '@/components/challenges/ChallengeStatusBadge';
import { Button } from '@/components/ui/button';
import { useUpdateChallenge } from '@/lib/api/hooks/useChallengeMutations';
import type { ChallengeStatus } from '@/lib/schemas/challenge';

type Props = {
  challengeId: string;
  currentStatus: ChallengeStatus;
};

export function StatusTransitionButtons({
  challengeId,
  currentStatus,
}: Props) {
  const update = useUpdateChallenge(challengeId);

  // Terminal state — render the badge read-only with a short note. No
  // buttons because the FSM has no outgoing edges.
  if (currentStatus !== 'active') {
    return (
      <div className="flex flex-col gap-2">
        <div className="flex items-center gap-2">
          <ChallengeStatusBadge status={currentStatus} />
          <span className="text-sm text-muted-foreground">
            Terminal status — cannot change
          </span>
        </div>
      </div>
    );
  }

  const onTransition = async (target: ChallengeStatus) => {
    try {
      await update.mutateAsync({ status: target });
    } catch {
      // Hook already toasted via normalizeApiError (includes server's FSM
      // detail on 422). Stay on the page; the row didn't change.
    }
  };

  return (
    <div className="flex flex-wrap items-center gap-2">
      <Button
        type="button"
        variant="secondary"
        onClick={() => onTransition('completed')}
        disabled={update.isPending}
      >
        <CheckCircle2 aria-hidden />
        {update.isPending ? 'Updating…' : 'Mark completed'}
      </Button>
      <Button
        type="button"
        variant="outline"
        onClick={() => onTransition('abandoned')}
        disabled={update.isPending}
      >
        <CircleSlash aria-hidden />
        {update.isPending ? 'Updating…' : 'Mark abandoned'}
      </Button>
    </div>
  );
}
