// Component test — ScanUpload.
//
// Asserts:
//   1. Initial render shows the trigger button + helper copy.
//   2. Picking a file fires the upload mutation; on success `onUploaded` is
//      called with the new scan_id.
//
// We don't test camera capture (jsdom has no real camera) — the
// `accept`/`capture` attributes are static and the file input's onChange
// fires identically for picker + camera flows.

import { describe, it, expect, vi } from 'vitest';
import { http, HttpResponse } from 'msw';

import { renderWithProviders, screen, fireEvent } from '@/lib/test-utils';
import { ScanUpload } from './ScanUpload';
import { server } from '../../vitest.setup';

const PAGE_ID = 'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa';
const CHALLENGE_ID = 'bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb';
const SCAN_ID = 'cccccccc-cccc-cccc-cccc-cccccccccccc';

describe('ScanUpload', () => {
  it('renders the trigger button initially', () => {
    renderWithProviders(
      <ScanUpload pageId={PAGE_ID} challengeId={CHALLENGE_ID} onUploaded={() => {}} />,
    );
    expect(
      screen.getByRole('button', { name: /tomar o elegir foto/i }),
    ).toBeInTheDocument();
  });

  it('calls onUploaded with the new scan_id on successful upload', async () => {
    server.use(
      http.post('http://localhost/api/v1/scans', () =>
        HttpResponse.json(
          { scan_id: SCAN_ID, processing_status: 'pending' },
          { status: 202 },
        ),
      ),
    );

    const onUploaded = vi.fn();
    renderWithProviders(
      <ScanUpload pageId={PAGE_ID} challengeId={CHALLENGE_ID} onUploaded={onUploaded} />,
    );

    // Programmatically set a file on the hidden input + dispatch change.
    // userEvent.upload would also work but bypasses the visually-hidden
    // class trick — fireEvent gives us deterministic control.
    const input = screen.getByTestId('scan-upload-input') as HTMLInputElement;
    const file = new File(['fake-bytes'], 'photo.jpg', { type: 'image/jpeg' });

    Object.defineProperty(input, 'files', {
      value: [file],
      configurable: true,
    });
    fireEvent.change(input);

    await screen.findByTestId('scan-upload-filename');
    // The filename indicator appears synchronously; the upload resolves on
    // the next tick. The mock's success leads to onUploaded being called
    // with SCAN_ID.
    await new Promise((r) => setTimeout(r, 50));
    expect(onUploaded).toHaveBeenCalledWith(SCAN_ID);
  });
});
