// PdfBundleDownloadButton — "Download all" CTA on the challenge pages page.
//
// Mirrors the PageRenderButton flow: click → open PdfVariantPickerDialog →
// click a variant card → trigger the bulk download. The bundle endpoint
// is GET /api/v1/challenges/{id}/pdf-bundle?pdf_variant=...; the server
// concatenates every page's render with the requested variant into a
// single attachment-disposition PDF and the browser saves it to disk.
//
// We REUSE PdfVariantPickerDialog verbatim. The picker's existing
// "click a card → fire onPick(variant)" semantics map naturally to
// "user picks the variant they want for the bundle" — no second
// confirmation step is needed because the cards SHOW the user
// exactly what they're about to download.
//
// Why window.open (not fetch→blob→createObjectURL):
//   The bundle endpoint emits Content-Disposition: attachment; filename=...
//   so a same-origin window.open delegates everything to the browser:
//   the suggested filename comes from the response header, the save
//   prompt is the OS-native one, and we don't need to manage object
//   URLs / lifecycle. The popup-blocker contract holds — see ADR D11
//   (PageRenderButton header) — because window.open is invoked from
//   the SYNCHRONOUS click handler on the variant card (not after an
//   await).
//
// Disabled-when-empty: the parent component (challenges/[id]/pages/page)
// computes pageCount from the usePages query and threads it down. We
// disable the button when 0 — there's nothing to bundle and the
// server would 404 anyway.

'use client';

import { useState } from 'react';

import { Button } from '@/components/ui/button';
import { type PdfVariant } from '@/lib/schemas/template';

import { PdfVariantPickerDialog } from './PdfVariantPickerDialog';

type Props = {
  challengeId: string;
  /**
   * Number of pages currently instantiated for the challenge. The
   * button is disabled when this is 0 (nothing to bundle).
   */
  pageCount: number;
};

export function PdfBundleDownloadButton({ challengeId, pageCount }: Props) {
  const [pickerOpen, setPickerOpen] = useState(false);
  const disabled = pageCount === 0;

  const handleOpenPicker = () => {
    setPickerOpen(true);
  };

  // Synchronous handler — the browser's popup-blocker requires
  // window.open to be reached without an `await` between the click
  // and the call. The picker's onPick callback IS a fresh user-gesture
  // handler (the user clicked a button), so this is popup-safe.
  const handlePick = (variant: PdfVariant) => {
    setPickerOpen(false);
    const url = `/api/v1/challenges/${challengeId}/pdf-bundle?pdf_variant=${encodeURIComponent(
      variant,
    )}`;
    // Same-origin via Next's /api/v1/* rewrite (D6). The server emits
    // attachment-disposition so the browser saves rather than navigates.
    window.open(url, '_self');
  };

  return (
    <>
      <Button
        type="button"
        variant="outline"
        onClick={handleOpenPicker}
        disabled={disabled}
        aria-label="Download all pages as a single PDF"
        title={disabled ? 'No pages to bundle yet' : undefined}
      >
        Download all
      </Button>

      <PdfVariantPickerDialog
        open={pickerOpen}
        onOpenChange={setPickerOpen}
        initialVariant="default"
        onPick={handlePick}
      />
    </>
  );
}
