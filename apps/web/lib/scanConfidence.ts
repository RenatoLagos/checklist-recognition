// scanConfidence — pure helpers for the Quick Scan auto-confirm decision.
//
// The scan_processor (BackgroundTask) writes per-item CV results into
// `scans.raw_cv` as a JSON object keyed by template_item_id:
//
//   raw_cv["<item_id>"] = { value: 'filled' | 'empty' | 'ambiguous', confidence: 0..1 }
//
// The Quick Scan UX (ADR follow-up — see /scan route) wants to skip the
// review step when the CV pipeline is confident enough about EVERY item.
// "Confident enough" is a single tunable: every item must report
// `confidence >= QUICK_SCAN_CONFIDENCE_THRESHOLD`.
//
// The threshold lives here (not in env) on purpose — see ADR thread for
// "Quick Scan UX Phase 1": v1 ships with a fixed value so the UX behavior
// is reproducible across users and analytics. Bumping it is a code change
// + redeploy on purpose. If we ever need an env override, do it here in
// one place and keep the export name stable.

/**
 * Quick Scan auto-confirm threshold (per-item confidence).
 *
 * If EVERY item in `raw_cv` reports `confidence >= this`, the Quick Scan
 * route auto-confirms the CV-decoded values without showing the review UI.
 * Otherwise the user is sent to the existing wizard's review step at
 * `/challenges/[id]/pages/[pageId]/scan?scanId=...`.
 *
 * 0.85 was picked as the v1 default because the scan_engine's calibrated
 * `confidence` already accounts for the empty/filled gap — values above
 * ~0.8 in dev fixtures are essentially never wrong, and 0.85 leaves
 * headroom for less-than-ideal photos. Bump to 0.9 if we ever see
 * false-positive auto-confirms in the wild.
 */
export const QUICK_SCAN_CONFIDENCE_THRESHOLD = 0.85;

/** Loose shape for raw_cv as it lands on the wire — `unknown` because the
 *  OpenAPI schema types it as `Record<string, never>`. We do the narrowing
 *  in `shouldAutoConfirm` below. */
export type RawCvLike = Record<string, unknown> | null | undefined;

type RawCvEntry = {
  value?: unknown;
  confidence?: unknown;
};

function isRawCvEntry(input: unknown): input is RawCvEntry {
  return typeof input === 'object' && input !== null;
}

/**
 * Decide whether the Quick Scan route should auto-confirm the CV result
 * without showing the review UI.
 *
 * Rules:
 * - `raw_cv` must be a non-null object with at least one entry. An
 *   empty / nullish raw_cv means the pipeline produced nothing usable
 *   — fall back to the review UI.
 * - EVERY entry must have a numeric `confidence >= threshold`. Missing
 *   confidence, NaN, or non-number → not auto-confirmable.
 * - `value === 'ambiguous'` → not auto-confirmable, even if confidence
 *   crosses the bar (the pipeline itself flagged uncertainty).
 *
 * Pure: no side effects, no React, no client-only APIs. Lives outside of
 * any component so the unit test can stay tiny.
 *
 * @param rawCv The `scan.raw_cv` blob from the API.
 * @param threshold Per-item confidence floor; defaults to
 *   `QUICK_SCAN_CONFIDENCE_THRESHOLD`.
 * @returns `true` iff every item is above-threshold and not ambiguous.
 */
export function shouldAutoConfirm(
  rawCv: RawCvLike,
  threshold: number = QUICK_SCAN_CONFIDENCE_THRESHOLD,
): boolean {
  if (!rawCv || typeof rawCv !== 'object') return false;
  const entries = Object.values(rawCv);
  // Empty raw_cv → no signal, never auto-confirm. The review path will
  // surface "no items detected" / failure copy via ScanFailedStates.
  if (entries.length === 0) return false;

  for (const entry of entries) {
    if (!isRawCvEntry(entry)) return false;
    if (entry.value === 'ambiguous') return false;
    const conf = entry.confidence;
    if (typeof conf !== 'number' || !Number.isFinite(conf)) return false;
    if (conf < threshold) return false;
  }
  return true;
}

/**
 * Build the `ScanConfirmRequest.values` payload from the raw_cv blob.
 *
 * Used only on the auto-confirm path: we already know every entry is
 * above-threshold and not ambiguous (caller checked `shouldAutoConfirm`),
 * so each entry maps `value === 'filled' → true`, otherwise → false.
 *
 * Items absent from raw_cv (data drift between roi_map and CV) are
 * skipped — the caller should pass the raw_cv directly so the keys ARE
 * the template_item_ids the pipeline saw.
 *
 * @param rawCv The `scan.raw_cv` blob from the API.
 * @returns A list of `{ template_item_id, value_bool }` entries ready to
 *   send to PATCH /api/v1/scans/{scan_id}/confirm.
 */
export function buildAutoConfirmValues(
  rawCv: RawCvLike,
): { template_item_id: string; value_bool: boolean }[] {
  if (!rawCv || typeof rawCv !== 'object') return [];
  const out: { template_item_id: string; value_bool: boolean }[] = [];
  for (const [itemId, entry] of Object.entries(rawCv)) {
    if (!isRawCvEntry(entry)) continue;
    out.push({
      template_item_id: itemId,
      value_bool: entry.value === 'filled',
    });
  }
  return out;
}
