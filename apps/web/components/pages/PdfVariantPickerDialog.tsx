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

import { Check } from 'lucide-react';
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
        IMPORTANT — sm: prefix is load-bearing. The shadcn DialogContent
        has `sm:max-w-sm` baked into its base classes; an unprefixed
        `max-w-Xxl` does NOT override it because tailwind-merge treats
        responsive scopes independently and the unprefixed rule loses
        the CSS cascade fight at sm+ viewports. The fix is to override
        at the SAME breakpoint scope: sm:max-w-6xl wins because it's
        the same modifier with a wider value.

        6xl = 72rem = 1152px. With 3 cards + gap + padding we get
        ~340px per card, and the A4 (210/297) image inside renders
        at ~340×480 — the QR block, day-of-total band, and ornament
        glyph are all clearly legible at that thumbnail size.

        max-w-[calc(100%-2rem)] from the base also kicks in below sm
        (full-width minus 16px gutters) so mobile keeps the
        single-column layout.
      */}
      <DialogContent
        aria-describedby="pdf-variant-picker-desc"
        className="sm:max-w-6xl"
      >
        <DialogHeader>
          <DialogTitle className="text-xl">Choose PDF style</DialogTitle>
          <DialogDescription id="pdf-variant-picker-desc">
            Click a design to render the page. You can change it any time
            you re-render.
          </DialogDescription>
        </DialogHeader>

        <div className="grid grid-cols-1 gap-6 pt-2 sm:grid-cols-3">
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
                aria-pressed={isInitial}
                className={`group relative flex flex-col gap-3 rounded-xl border bg-background p-3 text-left transition-all duration-150 hover:-translate-y-0.5 hover:shadow-lg focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-foreground focus-visible:ring-offset-2 disabled:cursor-not-allowed disabled:opacity-60 disabled:hover:translate-y-0 disabled:hover:shadow-none ${
                  isInitial
                    ? 'border-foreground ring-2 ring-foreground/10'
                    : 'border-border'
                }`}
              >
                {/* "Last used" check badge in the top-right corner of the
                    previously-selected card. Subtle but unmistakeable —
                    anchors the user to their last choice without making
                    the unselected cards feel disabled. */}
                {isInitial && (
                  <span
                    className="absolute right-3 top-3 z-10 flex h-7 w-7 items-center justify-center rounded-full bg-foreground text-background shadow"
                    aria-hidden="true"
                  >
                    <Check className="h-4 w-4" strokeWidth={3} />
                  </span>
                )}

                {/*
                  A4 aspect ratio (210/297) keeps the thumbnails proportional
                  to the printed page, so picking visually maps to the real
                  output. fill + sizes lets next/image pick the right image
                  size per breakpoint. White bg + shadow-sm gives the cards
                  a "page on desk" feel.
                */}
                <div className="relative aspect-[210/297] w-full overflow-hidden rounded-md border border-border/60 bg-white shadow-sm">
                  <Image
                    src={`/pdf-previews/${variant}.png`}
                    alt={`${meta.label} style preview`}
                    fill
                    sizes="(min-width: 1024px) 360px, (min-width: 640px) 33vw, 90vw"
                    className="object-contain"
                  />
                </div>
                <div className="flex items-center justify-between px-1">
                  <span className="text-base font-semibold tracking-tight">
                    {meta.label}
                  </span>
                  <span className="text-[11px] uppercase tracking-wider text-muted-foreground">
                    {meta.tagline.split(' · ')[1] ?? ''}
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
