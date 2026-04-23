// ChallengeCard — a single row in the /challenges master list.
//
// Dumb component, same contract as TemplateCard: takes a ChallengeRead and
// wraps a Card in a next/link to the detail route. No data fetching, no
// mutations. Easy to test, easy to reuse (e.g. later in a page-instance
// picker).
//
// What we surface:
//   - name (user-visible label)
//   - date range:   start_date → end_date  (or "ongoing" if end_date is null)
//   - total_days   (small badge so the "30-day challenge" metadata is scannable)
//   - ChallengeStatusBadge
//
// The card is one big link target with a visible focus ring so keyboard
// users can tab to each row and press Enter — same pattern as TemplateCard.

import Link from 'next/link';
import type { ComponentProps } from 'react';

import { ChallengeStatusBadge } from '@/components/challenges/ChallengeStatusBadge';
import { Badge } from '@/components/ui/badge';
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from '@/components/ui/card';
import type { ChallengeRead } from '@/lib/api/hooks/useChallenges';
import type { ChallengeStatus } from '@/lib/schemas/challenge';

type Props = {
  challenge: ChallengeRead;
} & Omit<ComponentProps<typeof Link>, 'href' | 'children'>;

function formatDate(iso: string): string {
  // Server returns ISO-8601 date (YYYY-MM-DD). We keep the literal for now;
  // the browser's Intl layer can be wired in Phase 6 if the locale nuance
  // matters. Rendering the literal avoids SSR/CSR locale mismatch warnings
  // that Intl can produce on first paint.
  return iso;
}

function formatRange(start: string, end?: string | null): string {
  return end ? `${formatDate(start)} → ${formatDate(end)}` : `${formatDate(start)} → ongoing`;
}

export function ChallengeCard({ challenge, className, ...linkProps }: Props) {
  return (
    <Link
      {...linkProps}
      href={`/challenges/${challenge.id}`}
      className={
        'block rounded-xl outline-none transition-colors focus-visible:ring-2 focus-visible:ring-ring' +
        (className ? ` ${className}` : '')
      }
    >
      <Card className="h-full transition-colors hover:bg-accent/40">
        <CardHeader>
          <div className="flex items-start justify-between gap-2">
            <div className="min-w-0">
              <CardTitle className="truncate text-base">
                {challenge.name}
              </CardTitle>
              <CardDescription className="truncate">
                {formatRange(challenge.start_date, challenge.end_date)}
              </CardDescription>
            </div>
            <ChallengeStatusBadge
              status={challenge.status as ChallengeStatus}
            />
          </div>
        </CardHeader>
        <CardContent className="flex items-center justify-between gap-2">
          {challenge.description ? (
            <p className="truncate text-sm text-muted-foreground">
              {challenge.description}
            </p>
          ) : (
            <span className="text-sm text-muted-foreground">
              No description
            </span>
          )}
          <Badge variant="outline" aria-label={`${challenge.total_days} days`}>
            {challenge.total_days}{' '}
            {challenge.total_days === 1 ? 'day' : 'days'}
          </Badge>
        </CardContent>
      </Card>
    </Link>
  );
}
