// PdfVariantPickerDialog — modal that lets the user pick the PDF design
// at DOWNLOAD TIME (replaces the broken Select-on-form UX).
//
// Why a modal at render time and not a Select on the create/edit form:
//   - The Select trigger flattened the label + description on top of each
//     other and broke the dialog layout (M9 Phase 1 UX bug).
//   - A modal lets us SHOW the user what they're picking — three thumbnail
//     images of the rendered styles. Way more honest than picking a label.
//   - The variant becomes a per-render choice instead of a "form-set"
//     setting. The render endpoint persists the last-used variant onto
//     the template row so the modal opens highlighted on the user's
//     previous choice.
//
// Cards are clickable BUTTONS (semantic picker). Clicking a card calls
// `onPick(variant)`; the parent (PageRenderButton) is responsible for
// closing the modal afterward and kicking off the render mutation.
//
// Why next/image: Next.js serves /public assets through its image
// optimization pipeline (responsive sizes, lazy load, layout shift
// avoidance). The previews are A4 thumbnails (~40KB) so the savings on
// mobile add up. Path must start with `/` — the file lives at
// apps/web/public/pdf-previews/{variant}.png and is served verbatim.

'use client';

import Image from 'next/image';

import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import {
  PDF_VARIANTS,
  PDF_VARIANT_LABELS,
  type PdfVariant,
} from '@/lib/schemas/template';

type Props = {
  /** Controlled open state — owned by the parent. */
  open: boolean;
  onOpenChange: (next: boolean) => void;
  /**
   * Currently-highlighted variant on open. Drawn from the template row's
   * persisted preference; defaults to 'default' on never-rendered templates.
   */
  initialVariant?: PdfVariant;
  /** Called when the user clicks a variant card. The parent closes the modal. */
  onPick: (variant: PdfVariant) => void;
  /** Disable the cards while a render is pending. */
  isPending?: boolean;
};

export function PdfVariantPickerDialog({
  open,
  onOpenChange,
  initialVariant = 'default',
  onPick,
  isPending = false,
}: Props) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      {/*
        max-w-3xl + 3-column grid keeps the previews readable on desktop
        without forcing a horizontal scroll on mobile (single column when
        below the sm breakpoint). Default DialogContent is sm:max-w-sm,
        which would crush the thumbnails — overriding to 3xl is intentional.
      */}
      <DialogContent
        aria-describedby="pdf-variant-picker-desc"
        className="max-w-3xl"
      >
        <DialogHeader>
          <DialogTitle>Choose PDF style</DialogTitle>
          <DialogDescription id="pdf-variant-picker-desc">
            Click a design to render the page. You can change it any time
            you re-render.
          </DialogDescription>
        </DialogHeader>

        <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
          {PDF_VARIANTS.map((variant) => {
            const meta = PDF_VARIANT_LABELS[variant];
            const isInitial = variant === initialVariant;
            return (
              <button
                key={variant}
                type="button"
                onClick={() => onPick(variant)}
                disabled={isPending}
                aria-label={`Choose ${meta.label} style`}
                className={`group relative flex flex-col gap-2 rounded-lg border-2 bg-background p-3 text-left transition hover:border-foreground hover:shadow-md focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:cursor-not-allowed disabled:opacity-50 ${
                  isInitial ? 'border-foreground' : 'border-border'
                }`}
              >
                {/*
                  A4 aspect ratio (210/297) keeps the thumbnails proportional
                  to the printed page, so picking visually maps to the real
                  output. fill + sizes lets next/image pick the right image
                  size per breakpoint.
                */}
                <div className="relative aspect-[210/297] w-full overflow-hidden rounded border bg-muted">
                  <Image
                    src={`/pdf-previews/${variant}.png`}
                    alt={`${meta.label} style preview`}
                    fill
                    sizes="(min-width: 640px) 30vw, 90vw"
                    className="object-contain"
                  />
                </div>
                <div className="flex flex-col gap-0.5">
                  <span className="text-sm font-medium">{meta.label}</span>
                  <span className="text-xs text-muted-foreground">
                    {meta.description}
                  </span>
                </div>
              </button>
            );
          })}
        </div>
      </DialogContent>
    </Dialog>
  );
}
