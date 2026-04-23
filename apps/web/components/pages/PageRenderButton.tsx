// PageRenderButton — one-click PDF generate / download on the page detail
// screen (M5 Phase 4, tasks 4.3 + 4.4).
//
// Two primary states, driven entirely by `page.pdf_file_path`:
//
//   ┌───────────────────────┬────────────────────────────────────────────────┐
//   │ pdf_file_path === null │ "Generate PDF"  → POST /pages/{id}/render     │
//   │                       │ on success: sonner toast + cache invalidation │
//   │                       │ — the button re-renders as "Download PDF"     │
//   │                       │ because the refreshed page row now carries    │
//   │                       │ a non-null pdf_file_path.                     │
//   ├───────────────────────┼────────────────────────────────────────────────┤
//   │ pdf_file_path != null │ "Download PDF" → window.open(/pdf, _blank)    │
//   │                       │ + a small secondary "Regenerate" link that    │
//   │                       │ re-invokes the mutation. On success the main  │
//   │                       │ button stays "Download PDF" (page.pdf_file_path
//   │                       │ was already non-null and stays non-null).     │
//   └───────────────────────┴────────────────────────────────────────────────┘
//
// ADR D11 — why window.open (not fetch→blob→createObjectURL):
//   Same-origin request (Next rewrites /api/v1/* → api:8000), the server
//   emits `Content-Disposition: inline; filename="<page_id>.pdf"`, so the
//   browser opens the PDF in a new tab with a sensible suggested filename
//   on the user's Save action. No memory churn, no URL.revokeObjectURL
//   dance. `noopener,noreferrer` avoids the opener-window attack surface.
//
// Popup-blocker guardrail: `window.open` MUST be called synchronously
// from the onClick handler. If we awaited any mutation first, the call
// would no longer be considered a direct user gesture and most browsers
// would block it. We therefore:
//   - Call `window.open(...)` synchronously in the Download branch.
//   - Do NOT auto-open the PDF after a successful render. The button
//     simply flips to "Download PDF" and the user takes a second click.
//   - The Regenerate link awaits the mutation but never calls
//     window.open — it's a pure refresh of the server-side artifact.
//
// Per spec web-render-button-b: no modal, no new route, no frontend
// unit tests in v1. Errors surface via the hook's sonner toast.

'use client';

import { Button } from '@/components/ui/button';
import { useRenderPage } from '@/lib/api/hooks/usePageMutations';
import type { PageInstanceRead } from '@/lib/api/hooks/usePages';

type Props = {
  page: PageInstanceRead;
  challengeId: string;
};

export function PageRenderButton({ page, challengeId }: Props) {
  const renderMutation = useRenderPage(page.id, challengeId);
  const hasPdf = page.pdf_file_path != null;

  const downloadUrl = `/api/v1/pages/${page.id}/pdf`;

  // GENERATE branch — fire the mutation; do NOT open the PDF after.
  const handleGenerate = () => {
    renderMutation.mutate();
  };

  // DOWNLOAD branch — open synchronously in a new tab. Must happen
  // directly in the handler (no await) so the popup-blocker doesn't
  // fire.
  const handleDownload = () => {
    window.open(downloadUrl, '_blank', 'noopener,noreferrer');
  };

  // REGENERATE branch — fire the mutation; keep the Download button
  // as-is afterwards. We do NOT auto-open the newly rendered PDF for
  // the same popup-blocker reason as Generate.
  const handleRegenerate = () => {
    renderMutation.mutate();
  };

  if (!hasPdf) {
    return (
      <Button
        type="button"
        variant="default"
        onClick={handleGenerate}
        disabled={renderMutation.isPending}
        aria-label="Generate PDF"
      >
        {renderMutation.isPending ? 'Generating…' : 'Generate PDF'}
      </Button>
    );
  }

  return (
    <div className="flex items-center gap-2">
      <Button
        type="button"
        variant="default"
        onClick={handleDownload}
        disabled={renderMutation.isPending}
        aria-label="Download PDF"
      >
        Download PDF
      </Button>
      <Button
        type="button"
        variant="link"
        size="sm"
        onClick={handleRegenerate}
        disabled={renderMutation.isPending}
        aria-label="Regenerate PDF"
      >
        {renderMutation.isPending ? 'Regenerating…' : 'Regenerate'}
      </Button>
    </div>
  );
}
