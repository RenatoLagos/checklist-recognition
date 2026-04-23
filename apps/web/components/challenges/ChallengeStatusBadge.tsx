// ChallengeStatusBadge — one-liner visual for a challenge's FSM state.
//
// Rules (per design #286 — a11y patterns):
//   - Status is conveyed by BOTH color AND text. Never color-only, so the
//     badge is legible for color-blind users and screen readers alike.
//   - Lucide icon is decorative (aria-hidden); the visible label carries the
//     semantic.
//   - Variant mapping is a lookup table, not a switch-ish ternary, so adding
//     a future status (e.g. "paused") is a single-line change.
//
// Variant choices:
//   - active     → default  (neutral "in progress", primary color emphasis)
//   - completed  → secondary (done, muted success — we don't want the list
//                             screaming in green for long-running users)
//   - abandoned  → destructive (soft red; signals the terminal "gave up" leg
//                               of the FSM without being alarming)
//
// The FSM lives on the server; this component just visualizes the current
// value. Transitions are triggered via StatusTransitionButtons in Phase 5.

import { CheckCircle2, CircleDashed, CircleSlash } from 'lucide-react';

import { Badge } from '@/components/ui/badge';
import type { ChallengeStatus } from '@/lib/schemas/challenge';

type BadgeVariant = 'default' | 'secondary' | 'destructive' | 'outline';

const STATUS_META: Record<
  ChallengeStatus,
  { label: string; variant: BadgeVariant; Icon: typeof CheckCircle2 }
> = {
  active: { label: 'Active', variant: 'default', Icon: CircleDashed },
  completed: { label: 'Completed', variant: 'secondary', Icon: CheckCircle2 },
  abandoned: { label: 'Abandoned', variant: 'destructive', Icon: CircleSlash },
};

type Props = {
  status: ChallengeStatus;
  className?: string;
};

export function ChallengeStatusBadge({ status, className }: Props) {
  const meta = STATUS_META[status];
  const Icon = meta.Icon;
  return (
    <Badge
      variant={meta.variant}
      className={className}
      aria-label={`Status: ${meta.label}`}
    >
      <Icon aria-hidden />
      {meta.label}
    </Badge>
  );
}
