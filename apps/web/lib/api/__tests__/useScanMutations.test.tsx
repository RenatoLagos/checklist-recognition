// Hook tests — useUploadScan + useConfirmScan.
//
// We assert:
//   1. Upload posts multipart and returns the new scan_id.
//   2. Confirm sends the typed body and resolves with the read envelope.
//
// We do NOT assert query invalidation directly — the hook's contract is
// "after onSuccess, dependent queries re-fetch". Asserting that requires a
// second seeded query which adds noise. Verifying the network call + the
// returned data is the right granularity for a unit test of the mutation.

import { describe, it, expect } from 'vitest';
import { http, HttpResponse } from 'msw';

import { renderWithProviders, screen, userEvent } from '@/lib/test-utils';
import { useUploadScan, useConfirmScan } from '@/lib/api/hooks/useScanMutations';
import { server } from '../../../vitest.setup';

const SCAN_ID = 'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa';
const PAGE_ID = 'bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb';
const CHALLENGE_ID = 'cccccccc-cccc-cccc-cccc-cccccccccccc';
const ITEM_ID = 'dddddddd-dddd-dddd-dddd-dddddddddddd';

// Minimal Blob-as-File factory. jsdom's `File` constructor works in test mode.
function makeFile(name = 'photo.jpg'): File {
  return new File(['fake-bytes'], name, { type: 'image/jpeg' });
}

function UploadProbe() {
  const upload = useUploadScan();
  return (
    <div>
      <button
        type="button"
        onClick={() => upload.mutate({ file: makeFile() })}
      >
        upload
      </button>
      {upload.isSuccess && <div>scan-id: {upload.data?.scan_id}</div>}
      {upload.isError && <div>error: {upload.error.message}</div>}
    </div>
  );
}

function ConfirmProbe() {
  const confirm = useConfirmScan(SCAN_ID, PAGE_ID, CHALLENGE_ID);
  return (
    <div>
      <button
        type="button"
        onClick={() =>
          confirm.mutate({
            values: [{ template_item_id: ITEM_ID, value_bool: true }],
            delete_image_on_confirm: false,
          })
        }
      >
        confirm
      </button>
      {confirm.isSuccess && <div>confirmed</div>}
      {confirm.isError && <div>error: {confirm.error.message}</div>}
    </div>
  );
}

describe('useUploadScan', () => {
  it('POSTs multipart to /api/v1/scans and resolves with scan_id', async () => {
    // We don't try to parse the multipart body inside the handler —
    // jsdom + MSW v2 + undici's multipart FormData round-tripping is fragile
    // (some Node versions throw on `request.formData()` because they read
    // a stream off Request that's already consumed elsewhere). Instead we
    // just assert the request HIT the right endpoint with multipart
    // content-type. The body shape is enforced by the OpenAPI schema +
    // the api integration tests.
    let captured: { method: string; contentType: string | null } | null = null;

    server.use(
      http.post('http://localhost/api/v1/scans', ({ request }) => {
        captured = {
          method: request.method,
          contentType: request.headers.get('content-type'),
        };
        return HttpResponse.json(
          { scan_id: SCAN_ID, processing_status: 'pending' },
          { status: 202 },
        );
      }),
    );

    const user = userEvent.setup();
    renderWithProviders(<UploadProbe />);
    await user.click(screen.getByRole('button', { name: 'upload' }));

    expect(await screen.findByText(`scan-id: ${SCAN_ID}`)).toBeInTheDocument();
    expect(captured).not.toBeNull();
    expect(captured!.method).toBe('POST');
    // Browser sets `multipart/form-data; boundary=...`; we just assert the
    // prefix to avoid coupling to the boundary string.
    expect(captured!.contentType ?? '').toContain('multipart/form-data');
  });

  it('surfaces 415 unsupported_media_type as an error toast (and isError state)', async () => {
    server.use(
      http.post('http://localhost/api/v1/scans', () =>
        HttpResponse.json(
          { detail: 'unsupported_media_type' },
          { status: 415 },
        ),
      ),
    );

    const user = userEvent.setup();
    renderWithProviders(<UploadProbe />);
    await user.click(screen.getByRole('button', { name: 'upload' }));

    expect(await screen.findByText(/error: unsupported_media_type/i)).toBeInTheDocument();
  });
});

describe('useConfirmScan', () => {
  it('PATCHes /scans/:id/confirm and resolves with the read envelope', async () => {
    let captured: { method: string; bodyValues: unknown } | null = null;

    server.use(
      http.patch(
        `http://localhost/api/v1/scans/${SCAN_ID}/confirm`,
        async ({ request }) => {
          const body = (await request.json()) as {
            values: Array<{ template_item_id: string; value_bool: boolean }>;
            delete_image_on_confirm: boolean;
          };
          captured = { method: request.method, bodyValues: body.values };
          return HttpResponse.json({
            scan_id: SCAN_ID,
            processing_status: 'completed',
            raw_cv: {},
            error: null,
            page_instance_id: PAGE_ID,
            created_at: '2026-04-25T00:00:00Z',
            processed_at: '2026-04-25T00:00:01Z',
          });
        },
      ),
    );

    const user = userEvent.setup();
    renderWithProviders(<ConfirmProbe />);
    await user.click(screen.getByRole('button', { name: 'confirm' }));

    expect(await screen.findByText('confirmed')).toBeInTheDocument();
    expect(captured).not.toBeNull();
    expect(captured!.method).toBe('PATCH');
    expect(captured!.bodyValues).toEqual([
      { template_item_id: ITEM_ID, value_bool: true },
    ]);
  });
});
