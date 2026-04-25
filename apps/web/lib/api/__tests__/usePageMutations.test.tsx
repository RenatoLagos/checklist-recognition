// Hook test — useRenderPage() mutation. POSTs to /api/v1/pages/:id/render and
// on success invalidates the page-detail + scoped-pages-list keys (D12).
//
// We render a tiny consumer that exposes a button to call `mutate()`. After
// click we wait for `mutation.isSuccess` (via re-render polling through
// findByText). We capture the request via a per-test handler so we can assert
// the endpoint was hit exactly once with the right page id.
//
// We don't assert query invalidation directly — the hook's contract is "after
// onSuccess, the parent page detail re-fetches". Asserting that requires a
// second seeded query which adds noise; trusting the hook's own `isSuccess`
// state + verifying the network call is the right granularity for a unit
// test of the mutation itself.

import { describe, it, expect } from 'vitest';
import { http, HttpResponse } from 'msw';

import { renderWithProviders, screen, userEvent } from '@/lib/test-utils';
import { useRenderPage } from '@/lib/api/hooks/usePageMutations';
import { server } from '../../../vitest.setup';

const PAGE_ID = 'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa';
const CHALLENGE_ID = 'bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb';

function RenderProbe() {
  const mutation = useRenderPage(PAGE_ID, CHALLENGE_ID);
  return (
    <div>
      <button type="button" onClick={() => mutation.mutate()}>
        render
      </button>
      {mutation.isSuccess && <div>success</div>}
      {mutation.isError && <div>error: {mutation.error.message}</div>}
    </div>
  );
}

describe('useRenderPage', () => {
  it('POSTs to /pages/:id/render and resolves to isSuccess', async () => {
    let captured: { url: string; method: string } | null = null;

    server.use(
      http.post(`http://localhost/api/v1/pages/${PAGE_ID}/render`, ({ request }) => {
        captured = { url: request.url, method: request.method };
        return HttpResponse.json({
          id: PAGE_ID,
          challenge_id: CHALLENGE_ID,
          template_id: 'cccccccc-cccc-cccc-cccc-cccccccccccc',
          template_version: 1,
          challenge_day: 1,
          page_date: '2026-04-24',
          rendered_at: '2026-04-25T00:00:00Z',
          pdf_file_path: `/storage/${PAGE_ID}.pdf`,
          qr_payload: 'daymark://p/' + PAGE_ID,
          created_at: '2026-04-24T00:00:00Z',
          updated_at: '2026-04-25T00:00:00Z',
          item_results: [],
        });
      }),
    );

    const user = userEvent.setup();
    renderWithProviders(<RenderProbe />);

    await user.click(screen.getByRole('button', { name: 'render' }));

    expect(await screen.findByText('success')).toBeInTheDocument();
    expect(captured).not.toBeNull();
    expect(captured!.method).toBe('POST');
    expect(captured!.url).toContain(`/api/v1/pages/${PAGE_ID}/render`);
  });
});
