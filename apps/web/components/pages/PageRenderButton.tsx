// PageRenderButton — one-click PDF generate / download on the page detail
// screen, with the M9 Phase 4 "pick the style at render time" flow.
//
// Three button states, driven by `page.pdf_file_path`:
//
//   ┌───────────────────────┬────────────────────────────────────────────────┐
//   │ pdf_file_path === null │ "Generate PDF"  → opens PdfVariantPickerDialog│
//   │                       │ — user picks a card → modal closes → mutation │
//   │                       │ runs → on success the refreshed page row      │
//   │                       │ carries pdf_file_path so the button flips to  │
//   │                       │ "Download PDF" / "Change style".              │
//   ├───────────────────────┼────────────────────────────────────────────────┤
//   │ pdf_file_path != null │ "Download PDF" → window.open(/pdf, _blank)    │
//   │                       │ + "Change style" → re-opens picker → render  │
//   │                       │ overwrites the file with the new variant.    │
//   └───────────────────────┴────────────────────────────────────────────────┘
//
// ⚠️ POPUP-BLOCKER CONTRACT:
//   `window.open` MUST be called SYNCHRONOUSLY from a user click handler.
//   Any `await` between the click and the `window.open` breaks the
//   "user gesture" chain and most browsers swallow the popup. So:
//     - Download branch: synchronous `window.open` directly in the
//       handler (no await before it).
//     - Picker pick: we DO NOT auto-open the PDF after the render
//       finishes. The button transitions to "Download PDF" via the
//       refreshed React Query cache (D12 invalidation in usePageMutations),
//       and the user clicks Download themselves — that click IS a fresh
//       synchronous user gesture, so the popup-blocker is happy.
//
// ADR D11 — why window.open (not fetch→blob→createObjectURL):
//   Same-origin request (Next rewrites /api/v1/* → api:8000), the server
//   emits ``Content-Disposition: inline; filename="<page_id>.pdf"``, so
//   the browser opens the PDF in a new tab with a sensible suggested
//   filename on the user's Save action. No memory churn, no
//   URL.revokeObjectURL dance. ``noopener,noreferrer`` avoids the
//   opener-window attack surface.
//
// English copy ("Generate PDF" / "Download PDF" / "Change style") matches
// the pre-existing button copy in this component (M5 was English). The
// modal title + body text live inside PdfVariantPickerDialog and stay in
// English for symmetry.

'use client';

import { useState } from 'react';

import { Button } from '@/components/ui/button';
import { useRenderPage } from '@/lib/api/hooks/usePageMutations';
import type { PageInstanceRead } from '@/lib/api/hooks/usePages';
import { type PdfVariant } from '@/lib/schemas/template';

import { PdfVariantPickerDialog } from './PdfVariantPickerDialog';

type Props = {
  page: PageInstanceRead;
  challengeId: string;
  /**
   * The template's currently-persisted variant — used to highlight the
   * matching card on modal open. The PageInstanceRead schema does NOT
   * carry the template body, so the parent (page detail) must thread it
   * through. Defaults to 'default' when undefined.
   */
  templateVariant?: PdfVariant;
};

export function PageRenderButton({
  page,
  challengeId,
  templateVariant,
}: Props) {
  const [pickerOpen, setPickerOpen] = useState(false);
  const renderMutation = useRenderPage(page.id, challengeId);
  const hasPdf = page.pdf_file_path != null;

  const downloadUrl = `/api/v1/pages/${page.id}/pdf`;

  // Synchronous handler — popup-blocker safe (see ADR D11 / popup contract
  // in the module header).
  const handleDownload = () => {
    window.open(downloadUrl, '_blank', 'noopener,noreferrer');
  };

  const handleOpenPicker = () => {
    setPickerOpen(true);
  };

  // Picker click handler. Closes the modal first, then awaits the render.
  // We DELIBERATELY don't auto-open the PDF after success — that would
  // trigger the popup-blocker because the click happened on the modal
  // card, not on a button that opens a window. The user clicks
  // "Download PDF" once the button transitions, which is a fresh
  // user gesture that's popup-safe.
  const handlePick = async (variant: PdfVariant) => {
    setPickerOpen(false);
    try {
      await renderMutation.mutateAsync({ variant });
      // On success: the React Query cache refresh in useRenderPage's
      // onSuccess invalidates keys.pages.detail(pageId), which re-runs
      // the parent's usePage query and feeds us a refreshed `page` prop
      // with pdf_file_path set. The button reads `hasPdf` on the next
      // render and flips to the "Download PDF" branch.
    } catch {
      // Hook already toasts via normalizeApiError — keep the modal closed
      // and let the user retry from the (still-Generate) button.
    }
  };

  return (
    <>
      {!hasPdf ? (
        <Button
          type="button"
          variant="default"
          onClick={handleOpenPicker}
          disabled={renderMutation.isPending}
          aria-label="Generate PDF"
        >
          {renderMutation.isPending ? 'Generating…' : 'Generate PDF'}
        </Button>
      ) : (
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
            variant="outline"
            size="sm"
            onClick={handleOpenPicker}
            disabled={renderMutation.isPending}
            aria-label="Change style"
          >
            {renderMutation.isPending ? 'Re-rendering…' : 'Change style'}
          </Button>
        </div>
      )}

      <PdfVariantPickerDialog
        open={pickerOpen}
        onOpenChange={setPickerOpen}
        initialVariant={templateVariant ?? 'default'}
        onPick={handlePick}
        isPending={renderMutation.isPending}
      />
    </>
  );
}
