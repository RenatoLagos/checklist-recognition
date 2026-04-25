// ScanReview — second step of the scan wizard (M7 Phase 4, task 4.5).
//
// Single screen showing one row per BOOLEAN template_item with:
//   - The item's label
//   - A chip indicating the CV-decoded value (filled / empty / ambiguous /
//     unknown), color-coded for at-a-glance scanning
//   - A confidence chip (numeric 0-100%)
//   - An editable Checkbox primitive (M6) defaulting to the CV-decoded value
//
// Below the rows, an opt-in "delete photo on confirm" toggle and a single
// Confirm button that fires `onConfirm` with the assembled payload.
//
// Boolean-only scope (ADR-039):
//   M7 covers ONLY `type === 'checkbox'` items. Text / number items remain
//   manual via the M4 path. We filter the templateItems array here; if a
//   template has zero booleans the user sees an empty-state card.
//
// Default-value derivation:
//   - raw_cv[item_id].value === 'filled'    → checked
//   - raw_cv[item_id].value === 'empty'     → unchecked
//   - raw_cv[item_id].value === 'ambiguous' → unchecked (let user decide)
//   - item missing from raw_cv (data drift) → unchecked, chip "—"
//
// State management:
//   Local React state for the editable checkbox values. NOT React Hook Form
//   — there's no per-row save here, just a single batched submit. RHF would
//   add weight without buying anything; a plain `useState<Map>` is enough.
//
// Submit behavior:
//   The Confirm button is disabled while the upstream mutation is pending
//   (the wizard passes `isSubmitting`). After click, the wizard transitions
//   `reviewing → confirming → done` and unmounts this component.

'use client';

import { useMemo, useState } from 'react';

import { Button } from '@/components/ui/button';
import { Badge } from '@/components/ui/badge';
import { Card, CardContent } from '@/components/ui/card';
import { Checkbox } from '@/components/ui/checkbox';
import { Label } from '@/components/ui/label';
import type { components } from '@/lib/api/schema';
import type { ScanReadResponse } from '@/lib/api/hooks/useScans';

type TemplateItemRead = components['schemas']['TemplateItemRead'];
type ScanConfirmItem = components['schemas']['ScanConfirmItem'];

type Props = {
  scan: ScanReadResponse;
  /** All items from the resolved page's template — may include text/number
   *  items, which we filter out to boolean only. */
  templateItems: TemplateItemRead[];
  /** Called when the user clicks Confirm. The wizard wraps this in the
   *  `useConfirmScan.mutateAsync` call. */
  onConfirm: (values: ScanConfirmItem[], deleteImageOnConfirm: boolean) => void;
  /** True while the confirm mutation is in flight; disables the submit
   *  button so double-clicks don't double-submit. */
  isSubmitting?: boolean;
};

type CvValue = 'filled' | 'empty' | 'ambiguous' | 'unknown';

type RawCvEntry = {
  value?: unknown;
  confidence?: unknown;
};

function readCvEntry(
  rawCv: ScanReadResponse['raw_cv'],
  itemId: string,
): { value: CvValue; confidence: number | null } {
  if (!rawCv) return { value: 'unknown', confidence: null };
  const entry = (rawCv as Record<string, RawCvEntry>)[itemId];
  if (!entry) return { value: 'unknown', confidence: null };

  const raw = entry.value;
  let value: CvValue = 'unknown';
  if (raw === 'filled' || raw === 'empty' || raw === 'ambiguous') {
    value = raw;
  }

  const confRaw = entry.confidence;
  const confidence = typeof confRaw === 'number' && Number.isFinite(confRaw)
    ? confRaw
    : null;

  return { value, confidence };
}

function CvValueChip({ value }: { value: CvValue }) {
  // Distinct colors per design #625: filled = primary, empty = muted,
  // ambiguous = warning-ish (use destructive's softer cousin via
  // shadcn `secondary`), unknown = outline.
  const variants: Record<
    CvValue,
    { variant: 'default' | 'secondary' | 'destructive' | 'outline'; label: string }
  > = {
    filled: { variant: 'default', label: 'Marcado' },
    empty: { variant: 'secondary', label: 'Vacío' },
    ambiguous: { variant: 'destructive', label: 'Ambiguo' },
    unknown: { variant: 'outline', label: '—' },
  };
  const cfg = variants[value];
  return (
    <Badge variant={cfg.variant} aria-label={`Detección: ${cfg.label}`}>
      {cfg.label}
    </Badge>
  );
}

function ConfidenceChip({ confidence }: { confidence: number | null }) {
  if (confidence === null) {
    return <Badge variant="outline">Confianza —</Badge>;
  }
  const pct = Math.round(confidence * 100);
  return (
    <Badge variant="outline" aria-label={`Confianza ${pct} por ciento`}>
      Confianza {pct}%
    </Badge>
  );
}

export function ScanReview({
  scan,
  templateItems,
  onConfirm,
  isSubmitting = false,
}: Props) {
  // Filter to boolean items only (ADR-039) and sort by position_index for
  // stable rendering across re-renders. Items hidden behind `is_active=false`
  // are filtered too — a deleted item shouldn't appear post-CV.
  const booleanItems = useMemo(() => {
    return templateItems
      .filter((item) => item.type === 'checkbox' && item.is_active)
      .sort((a, b) => a.position_index - b.position_index);
  }, [templateItems]);

  // Initial editable state derived from raw_cv. We MUST initialize the Map
  // lazily (function form of useState) so re-renders don't reset user edits.
  const [values, setValues] = useState<Map<string, boolean>>(() => {
    const map = new Map<string, boolean>();
    for (const item of templateItems) {
      if (item.type !== 'checkbox' || !item.is_active) continue;
      const cv = readCvEntry(scan.raw_cv, item.id);
      // Only `filled` defaults to true; ambiguous/unknown/empty default false
      // so the user has to explicitly check rather than accept a guess.
      map.set(item.id, cv.value === 'filled');
    }
    return map;
  });

  const [deleteImage, setDeleteImage] = useState(false);

  const handleToggle = (itemId: string, next: boolean) => {
    setValues((prev) => {
      const copy = new Map(prev);
      copy.set(itemId, next);
      return copy;
    });
  };

  const handleSubmit = () => {
    const payload: ScanConfirmItem[] = booleanItems.map((item) => ({
      template_item_id: item.id,
      value_bool: values.get(item.id) ?? false,
    }));
    onConfirm(payload, deleteImage);
  };

  if (booleanItems.length === 0) {
    return (
      <Card>
        <CardContent className="flex flex-col items-center gap-3 py-10 text-center">
          <h2 className="font-heading text-base font-medium">
            No hay checkboxes para revisar
          </h2>
          <p className="max-w-sm text-sm text-muted-foreground">
            Esta plantilla no tiene ítems de tipo checkbox. Volvé a la página
            para completarla manualmente.
          </p>
        </CardContent>
      </Card>
    );
  }

  return (
    <div className="flex flex-col gap-4" data-testid="scan-review">
      <h2 className="sr-only">Revisar resultados del escaneo</h2>

      <ul className="flex flex-col gap-3" role="list">
        {booleanItems.map((item) => {
          const cv = readCvEntry(scan.raw_cv, item.id);
          const checked = values.get(item.id) ?? false;
          const checkboxId = `scan-review-${item.id}`;
          return (
            <li
              key={item.id}
              className="flex flex-col gap-2 rounded-lg border p-4"
              data-testid="scan-review-row"
            >
              <div className="flex items-start justify-between gap-3">
                <Label
                  htmlFor={checkboxId}
                  className="min-w-0 cursor-pointer font-medium leading-none"
                >
                  {item.label}
                  {item.is_required ? (
                    <span aria-hidden className="ml-1 text-destructive">
                      *
                    </span>
                  ) : null}
                </Label>
                <div className="flex shrink-0 items-center gap-2">
                  <CvValueChip value={cv.value} />
                  <ConfidenceChip confidence={cv.confidence} />
                </div>
              </div>
              <div className="flex items-center gap-2">
                <Checkbox
                  id={checkboxId}
                  checked={checked}
                  onCheckedChange={(next) => handleToggle(item.id, next === true)}
                  aria-label={item.label}
                  disabled={isSubmitting}
                />
                <Label htmlFor={checkboxId} className="cursor-pointer text-sm">
                  {checked ? 'Hecho' : 'Sin hacer'}
                </Label>
              </div>
            </li>
          );
        })}
      </ul>

      <div className="flex items-center justify-between gap-3 rounded-lg border p-4">
        <div className="flex items-center gap-2">
          <Checkbox
            id="scan-review-delete-image"
            checked={deleteImage}
            onCheckedChange={(next) => setDeleteImage(next === true)}
            disabled={isSubmitting}
          />
          <Label htmlFor="scan-review-delete-image" className="cursor-pointer text-sm">
            Eliminar la foto al confirmar
          </Label>
        </div>
        <Button
          type="button"
          variant="default"
          onClick={handleSubmit}
          disabled={isSubmitting}
          aria-label="Confirmar resultados"
        >
          {isSubmitting ? 'Guardando…' : 'Confirmar'}
        </Button>
      </div>
    </div>
  );
}
