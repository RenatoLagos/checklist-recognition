// Smoke test for the page-agnostic Quick Scan route (`/scan`).
//
// What we cover:
//   1. Initial render: header copy + the ScanUpload trigger button are
//      visible (capture surface ready), and there's no review UI yet.
//   2. After uploading a file, the route transitions to the polling /
//      processing card. We don't drive the full BG-task lifecycle here
//      — that's covered by the auto-confirm helper unit tests + the
//      backend test suite. The smoke is "the FE wires the upload
//      mutation through to the polling state".
//
// What we DON'T cover:
//   - getUserMedia / camera permissions — the route uses an `<input
//     type="file" capture="environment">` which jsdom can't really
//     simulate beyond the file-picker fallback, and the ScanUpload
//     component is already tested in isolation.
//   - The auto-confirm path end-to-end — driving the polling +
//     PATCH /confirm chain through MSW would be brittle (timing-
//     dependent) and the helper that decides auto-confirmability is
//     already 100% covered by `scanConfidence.test.ts`.

import { describe, expect, it, vi } from 'vitest';
import { http, HttpResponse } from 'msw';

import { fireEvent, renderWithProviders, screen } from '@/lib/test-utils';
import QuickScanPage from './page';
import { server } from '../../vitest.setup';

const replaceMock = vi.fn();
const pushMock = vi.fn();

vi.mock('next/navigation', () => ({
  useRouter: () => ({
    replace: replaceMock,
    push: pushMock,
    back: vi.fn(),
    forward: vi.fn(),
    refresh: vi.fn(),
    prefetch: vi.fn(),
  }),
  usePathname: () => '/scan',
}));

describe('QuickScanPage (`/scan`)', () => {
  it('renders the header + upload trigger initially', () => {
    renderWithProviders(<QuickScanPage />);

    expect(
      screen.getByRole('heading', { name: /escanear página/i }),
    ).toBeInTheDocument();
    // The upload trigger from the shared ScanUpload component.
    expect(
      screen.getByRole('button', { name: /tomar o elegir foto/i }),
    ).toBeInTheDocument();

    // No spinner / failed states should be visible yet.
    expect(
      screen.queryByTestId('scan-quick-progress'),
    ).not.toBeInTheDocument();
    expect(screen.queryByTestId('scan-failed')).not.toBeInTheDocument();
  });

  it('moves to the processing state after a successful upload', async () => {
    const SCAN_ID = '11111111-1111-1111-1111-111111111111';

    server.use(
      http.post('http://localhost/api/v1/scans', () =>
        HttpResponse.json(
          { scan_id: SCAN_ID, processing_status: 'pending' },
          { status: 202 },
        ),
      ),
      // Keep the polling response in `processing` so the route stays
      // in the spinner state (we're not driving it through to confirm).
      http.get(`http://localhost/api/v1/scans/${SCAN_ID}`, () =>
        HttpResponse.json({
          scan_id: SCAN_ID,
          processing_status: 'processing',
          raw_cv: null,
          error: null,
          page_instance_id: null,
          created_at: '2026-04-29T00:00:00Z',
          processed_at: null,
        }),
      ),
    );

    renderWithProviders(<QuickScanPage />);

    const input = screen.getByTestId(
      'scan-upload-input',
    ) as HTMLInputElement;
    const file = new File(['fake-bytes'], 'photo.jpg', {
      type: 'image/jpeg',
    });
    Object.defineProperty(input, 'files', {
      value: [file],
      configurable: true,
    });
    fireEvent.change(input);

    // Once the upload mutation resolves and the FE flips to the
    // polling step, the spinner card mounts.
    expect(
      await screen.findByTestId('scan-quick-progress'),
    ).toBeInTheDocument();
  });
});
