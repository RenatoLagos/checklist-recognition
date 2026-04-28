// PageCard — one row in the /challenges/[id]/pages grid (M4 Phase 4, 4.2).
//
// Dumb presentational component: takes a PageInstanceRead and renders a card
// linking to the detail route `/challenges/[id]/pages/[pageId]` (the detail
// page lands in Phase 5 — link will 404 until then by design).
//
// What we surface:
//   - `day N / M` badge  — where M is the parent challenge.total_days
//   - display_date       — the verbatim human-readable date stored on the page
//   - iso_date           — small muted line underneath for disambiguation
//   - entries badge      — count of saved `item_results` on this page
//                          (full X/Y vs template items is a Phase 5 polish —
//                          this card would have to fetch every template to
//                          show a real "M total items" denominator, which is
//                          too expensive for the list. Entry count alone is
//                          already a useful progress signal.)
//
// Keyboard: whole card is one link target with the M3 focus ring.

import Link from 'next/link';
import type { ComponentProps } from 'react';

import { Badge } from '@/components/ui/badge';
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from '@/components/ui/card';
import type { PageInstanceRead } from '@/lib/api/hooks/usePages';
import { formatPageDateTitle } from '@/lib/datetime';

type Props = {
  page: PageInstanceRead;
  challengeId: string;
  /** Parent challenge.total_days — used for the "day N / M" badge. */
  totalDays: number;
} & Omit<ComponentProps<typeof Link>, 'href' | 'children'>;

export function PageCard({
  page,
  challengeId,
  totalDays,
  className,
  ...linkProps
}: Props) {
  const entryCount = page.item_results?.length ?? 0;
  return (
    <Link
      {...linkProps}
      href={`/challenges/${challengeId}/pages/${page.id}`}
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
                {formatPageDateTitle(page.iso_date)}
              </CardTitle>
              <CardDescription className="truncate">
                {page.iso_date}
              </CardDescription>
            </div>
            <Badge
              variant="secondary"
              aria-label={`day ${page.challenge_day} of ${totalDays || '—'}`}
            >
              Day {page.challenge_day}
              {totalDays > 0 ? ` / ${totalDays}` : ''}
            </Badge>
          </div>
        </CardHeader>
        <CardContent className="flex items-center justify-between gap-2">
          <span className="text-sm text-muted-foreground">
            Template v{page.template_version}
          </span>
          <Badge variant="outline">
            {entryCount} {entryCount === 1 ? 'entry' : 'entries'}
          </Badge>
        </CardContent>
      </Card>
    </Link>
  );
}
