// /habits/[id] segment layout (Phase 6, task 6.5 — a11y/meta polish).
//
// The id isn't known until the request, so we template the title statically
// ("Template · Daymark"). The detail page updates document.title at runtime
// once the TemplateRead resolves (see app/habits/[id]/page.tsx) — this metadata
// export is the SSR fallback.

import type { Metadata } from 'next';
import type { ReactNode } from 'react';

export const metadata: Metadata = {
  title: 'Template · Daymark',
  description: 'Edit a habit tracker template.',
};

export default function TemplateDetailSegmentLayout({
  children,
}: {
  children: ReactNode;
}) {
  return children;
}
