// Typed React Query hook for the Scan resource (M7).
//
//   - useScan(scanId, opts?)  →  GET /api/v1/scans/{scan_id}
//
// Polling (per design #624 + ADR-040):
//   The Phase 3 API runs CV processing OUT-OF-BAND via FastAPI BackgroundTasks.
//   The FE polls this endpoint until `processing_status` lands in a terminal
//   state — `completed`, `needs_review`, or `failed`. To keep the wire chatter
//   bounded we cap polling at 60 ticks at 1s cadence (60s ceiling).
//
// React Query's `refetchInterval` accepts either a number or a callback
// `(query) => number | false | undefined`. Returning `false` disables further
// refetching; we use this for both terminal-status detection AND the poll
// counter. Counter state lives on the query's data (no out-of-band ref) by
// reading the latest fetched envelope's `processing_status` AND by piggy-
// backing `dataUpdateCount` from the query state — every successful refetch
// bumps it, giving us a free counter.
//
// Contract:
//   - keyed on `keys.scans.detail(scanId)` so the confirm mutation can
//     invalidate.
//   - 404 → ApiError with status=404 (cross-user / unknown id; same dual-
//     scope guarantee as M4 pages).
//   - errors coerced via `normalizeApiError` for consistent toasts.

import { useQuery } from '@tanstack/react-query';

import { api } from '@/lib/api/client';
import { normalizeApiError } from '@/lib/api/errors';
import { ApiError } from '@/lib/api/hooks/useTemplate';
import { keys } from '@/lib/api/queryKeys';
import type { components } from '@/lib/api/schema';

export type ScanReadResponse = components['schemas']['ScanReadResponse'];

/** Terminal statuses that should STOP the poller. Mirrors the DB CHECK in
 *  scans.processing_status (`pending → processing → {completed, needs_review,
 *  failed}`). The first two are non-terminal and keep polling. */
const TERMINAL_STATUSES = new Set<string>([
  'completed',
  'needs_review',
  'failed',
]);

export type UseScanOptions = {
  /** Polling cadence in milliseconds. Default 1000 (1s) per design #624. */
  pollInterval?: number;
  /** Hard ceiling on poll ticks before giving up. Default 60 (60s at 1s). */
  maxPolls?: number;
};

/**
 * GET /api/v1/scans/{scan_id} — polling envelope.
 *
 * Stops polling when:
 *   1. `processing_status` reaches `{completed, needs_review, failed}`, OR
 *   2. The query's `dataUpdateCount` exceeds `maxPolls` (60s ceiling), OR
 *   3. The hook is disabled by the consumer (e.g. wizard left polling state).
 *
 * The wizard component owns step transitions — this hook ONLY produces the
 * server envelope and stops itself when nothing more is coming.
 */
export function useScan(scanId: string, opts: UseScanOptions = {}) {
  const pollInterval = opts.pollInterval ?? 1000;
  const maxPolls = opts.maxPolls ?? 60;

  return useQuery<ScanReadResponse, ApiError>({
    queryKey: keys.scans.detail(scanId),
    enabled: scanId.length > 0,
    queryFn: async () => {
      const { data, error, response } = await api.GET(
        '/api/v1/scans/{scan_id}',
        { params: { path: { scan_id: scanId } } },
      );
      if (error || !data) {
        throw new ApiError(normalizeApiError(error), response.status);
      }
      return data;
    },
    // refetchInterval callback: returning `false` halts polling. We halt on:
    //   - terminal status (CV finished — the wizard moves to review/failed).
    //   - poll exhaustion (dataUpdateCount > maxPolls — wizard transitions to
    //     a `failed{reason:'timeout'}` view via its own state machine).
    refetchInterval: (query) => {
      const status = query.state.data?.processing_status;
      if (status && TERMINAL_STATUSES.has(status)) return false;
      if (query.state.dataUpdateCount > maxPolls) return false;
      return pollInterval;
    },
    // Keep refetches firing even when the tab is hidden — phone users may
    // background the tab while uploading. React Query's default is to pause
    // background refetches; we override here. (Trade-off: a backgrounded
    // wizard keeps polling — bounded at 60 ticks.)
    refetchIntervalInBackground: true,
    // Retries are disabled — polling itself IS the retry. A 5xx mid-poll
    // would otherwise burn the maxPolls budget twice as fast.
    retry: false,
  });
}
