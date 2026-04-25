// Hook test — useTemplates() integrates with openapi-fetch + React Query +
// MSW v2. We render a tiny consumer component (rather than renderHook) so the
// QueryClientProvider wrapper from `renderWithProviders` is in scope and the
// hook resolves through its real pipeline.
//
// MSW handler URLs are SAME-ORIGIN absolute (`http://localhost/api/v1/...`).
// The api client baseUrl is '/' (D6) and our vitest.setup patches the Request
// constructor to resolve relative URLs against `http://localhost`. MSW v2
// matches handler patterns against the resolved request URL, so absolute
// handlers are the safe shape for per-test overrides.

import { describe, it, expect } from 'vitest';
import { http, HttpResponse } from 'msw';

import { renderWithProviders, screen } from '@/lib/test-utils';
import { useTemplates } from '@/lib/api/hooks/useTemplates';
import { server } from '../../../vitest.setup';

function TemplatesProbe() {
  const query = useTemplates();
  if (query.isPending) return <div>loading</div>;
  if (query.isError) return <div>error: {query.error.message}</div>;
  return (
    <ul>
      {query.data?.map((t) => (
        <li key={t.id}>{t.name}</li>
      ))}
    </ul>
  );
}

describe('useTemplates', () => {
  it('resolves through openapi-fetch + RQ pipeline and renders the rows', async () => {
    server.use(
      http.get('http://localhost/api/v1/templates', () =>
        HttpResponse.json([
          {
            id: '11111111-1111-1111-1111-111111111111',
            name: 'foo',
            title: 'Foo',
            subtitle: null,
            version: 1,
            paper_size: 'A4',
            language: 'es',
            layout_config: null,
            created_at: '2026-04-24T00:00:00Z',
            updated_at: '2026-04-24T00:00:00Z',
            is_active: true,
          },
        ]),
      ),
    );

    renderWithProviders(<TemplatesProbe />);

    expect(await screen.findByText('foo')).toBeInTheDocument();
  });
});
