// TemplateCard — a single row in the /habits master list.
//
// Intentionally a DUMB component: takes a TemplateRead, renders a card
// wrapped in a next/link to the detail route. No data fetching, no
// mutations, no state. That keeps the master list trivial to test and
// lets it be reused later (e.g. in a challenge's template picker).
//
// What we surface on the card:
//   - name (the "slug"-ish internal identifier — what power users recognize)
//   - title (the big printed headline)
//   - subtitle (optional, muted)
//   - Badge with `v{version}` (signals layout freshness — ADR-010)
//   - Badge with `{items.length} items` (so users can scan for empty templates)
//
// The whole card is one big link target (plus focus ring via shadcn) so
// keyboard users can tab to each card and press Enter.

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
import type { TemplateRead } from '@/lib/api/hooks/useTemplates';

type Props = {
  template: TemplateRead;
} & Omit<ComponentProps<typeof Link>, 'href' | 'children'>;

export function TemplateCard({ template, className, ...linkProps }: Props) {
  const itemCount = template.items.length;
  return (
    <Link
      {...linkProps}
      href={`/habits/${template.id}`}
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
                {template.title}
              </CardTitle>
              <CardDescription className="truncate">
                {template.name}
              </CardDescription>
            </div>
            <Badge variant="secondary" aria-label={`version ${template.version}`}>
              v{template.version}
            </Badge>
          </div>
        </CardHeader>
        <CardContent className="flex items-center justify-between gap-2">
          {template.subtitle ? (
            <p className="truncate text-sm text-muted-foreground">
              {template.subtitle}
            </p>
          ) : (
            <span className="text-sm text-muted-foreground">No subtitle</span>
          )}
          <Badge variant="outline">
            {itemCount} {itemCount === 1 ? 'item' : 'items'}
          </Badge>
        </CardContent>
      </Card>
    </Link>
  );
}
