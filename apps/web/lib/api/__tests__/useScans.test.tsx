// Hook test — useScan() polling.
//
// We mount a tiny consumer that exposes the latest `processing_status` to
// the DOM. MSW returns `pending` twice, then `completed` on the third call.
// The hook's `refetchInterval` callback should:
//   1. Poll while status is non-terminal.
//   2. Halt on terminal status (the consumer never sees a 4th call).
//
// We don't assert literal call counts via timers — they're flaky across
// jsdom timer modes. Instead we assert the visible status flips to
// `completed` and that the hook's data settles. The cadence test (1s
// interval) is irrelevant to the contract; the contract is "stops on
// terminal" which is what we check.

import { describe, it, expect } from 'vitest';
import { http, HttpResponse } from 'msw';

import { renderWithProviders, screen } from '@/lib/test-utils';
import { useScan } from '@/lib/api/hooks/useScans';
import { server } from '../../../vitest.setup';

const SCAN_ID = '11111111-2222-3333-4444-555555555555';

function ScanProbe({ scanId, pollInterval }: { scanId: string; pollInterval: number }) {
  // Tight cadence keeps the test fast — 50ms is enough for the polling
  // ticks to fire while still letting RTL `findByText` resolve before any
  // suite-level timeout.
  const query = useScan(scanId, { pollInterval });
  if (query.isPending) return <div>loading</div>;
  return <div data-testid="status">{query.data?.processing_status ?? 'no-data'}</div>;
}

describe('useScan', () => {
  it('polls until terminal status, then halts', async () => {
    let calls = 0;
    server.use(
      http.get(`http://localhost/api/v1/scans/${SCAN_ID}`, () => {
        calls += 1;
        const status = calls < 3 ? 'pending' : 'completed';
        return HttpResponse.json({
          scan_id: SCAN_ID,
          processing_status: status,
          raw_cv: status === 'completed' ? {} : null,
          error: null,
          page_instance_id: null,
          created_at: '2026-04-25T00:00:00Z',
          processed_at: status === 'completed' ? '2026-04-25T00:00:01Z' : null,
        });
      }),
    );

    renderWithProviders(<ScanProbe scanId={SCAN_ID} pollInterval={50} />);

    // Wait for the status to flip to `completed`. RTL retries until the
    // assertion passes or the test times out.
    expect(await screen.findByText('completed')).toBeInTheDocument();

    // Hook should have halted at terminal — give it a long-enough window
    // that any further ticks would have fired, then assert no more calls
    // landed.
    const callsAtHalt = calls;
    await new Promise((r) => setTimeout(r, 200));
    expect(calls).toBe(callsAtHalt);
  });

  it('surfaces failed status without polling forever', async () => {
    server.use(
      http.get(`http://localhost/api/v1/scans/${SCAN_ID}`, () =>
        HttpResponse.json({
          scan_id: SCAN_ID,
          processing_status: 'failed',
          raw_cv: null,
          error: 'qr_not_detected',
          page_instance_id: null,
          created_at: '2026-04-25T00:00:00Z',
          processed_at: '2026-04-25T00:00:01Z',
        }),
      ),
    );

    renderWithProviders(<ScanProbe scanId={SCAN_ID} pollInterval={50} />);

    expect(await screen.findByText('failed')).toBeInTheDocument();
  });
});
