// Default MSW v2 handlers for Daymark web tests.
//
// All paths are SAME-ORIGIN relative paths (no host) — this matches the
// openapi-fetch client baseUrl of '/' (D6 contract). MSW v2 in node mode
// matches relative request URLs against these path patterns.
//
// Defaults are intentionally minimal/empty so each test must override via
// `server.use(...)` to declare its expected fixture. This forces test intent
// to be explicit and prevents accidental coupling to default fixtures.

import { http, HttpResponse } from 'msw';

export const handlers = [
  // Auth / profile
  http.get('/api/v1/me', () =>
    HttpResponse.json({
      id: 'user-test-1',
      email: 'test@daymark.local',
      display_name: 'Test User',
      created_at: '2026-01-01T00:00:00Z',
    }),
  ),

  // Templates
  http.get('/api/v1/templates', () => HttpResponse.json([])),
  http.get('/api/v1/templates/:id', ({ params }) =>
    HttpResponse.json({
      id: params.id,
      name: 'Default',
      items: [],
      version: 1,
    }),
  ),
  http.post('/api/v1/templates', async ({ request }) => {
    const body = (await request.json()) as { name: string };
    return HttpResponse.json(
      { id: 'new-tpl', name: body.name, version: 1 },
      { status: 201 },
    );
  }),

  // Challenges
  http.get('/api/v1/challenges', () => HttpResponse.json([])),

  // Pages — render + download
  http.post('/api/v1/pages/:id/render', ({ params }) =>
    HttpResponse.json({
      id: params.id,
      pdf_file_path: `/storage/${params.id}.pdf`,
    }),
  ),
  http.get(
    '/api/v1/pages/:id/pdf',
    () =>
      new HttpResponse(new Blob(['%PDF-1.4'], { type: 'application/pdf' }), {
        status: 200,
      }),
  ),
];
