// Component test — PageRenderButton (Phase 4: picker modal at render time).
//
// Three states + the picker:
//   1. pdf_file_path === null → "Generate PDF" button. Click opens the
//      PdfVariantPickerDialog.
//   2. pdf_file_path != null  → "Download PDF" + "Change style". Don't
//      click Download (would call window.open and we have no need to
//      assert that here). Click "Change style" → picker opens.
//   3. Picker click on a card → mutation fires with `{pdf_variant: ...}`
//      against the MSW POST /pages/:id/render handler.

import { describe, it, expect } from 'vitest';
import { http, HttpResponse } from 'msw';

import { renderWithProviders, screen, userEvent } from '@/lib/test-utils';
import { PageRenderButton } from './PageRenderButton';
import type { PageInstanceRead } from '@/lib/api/hooks/usePages';
import { server } from '../../vitest.setup';

const PAGE_ID = 'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa';
const CHALLENGE_ID = 'bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb';

function makePage(overrides: Partial<PageInstanceRead> = {}): PageInstanceRead {
  return {
    id: PAGE_ID,
    challenge_id: CHALLENGE_ID,
    template_id: 'cccccccc-cccc-cccc-cccc-cccccccccccc',
    template_version: 1,
    challenge_day: 1,
    page_date: '2026-04-24',
    rendered_at: null,
    pdf_file_path: null,
    qr_payload: null,
    created_at: '2026-04-24T00:00:00Z',
    updated_at: '2026-04-24T00:00:00Z',
    item_results: [],
    ...overrides,
  } as PageInstanceRead;
}

describe('PageRenderButton', () => {
  it('renders "Generate PDF" when pdf_file_path is null', () => {
    renderWithProviders(
      <PageRenderButton page={makePage({ pdf_file_path: null })} challengeId={CHALLENGE_ID} />,
    );
    expect(screen.getByRole('button', { name: /generate pdf/i })).toBeInTheDocument();
  });

  it('renders "Download PDF" and "Change style" when pdf_file_path is set', () => {
    renderWithProviders(
      <PageRenderButton
        page={makePage({ pdf_file_path: '/storage/page.pdf' })}
        challengeId={CHALLENGE_ID}
      />,
    );
    expect(screen.getByRole('button', { name: /download pdf/i })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /change style/i })).toBeInTheDocument();
  });

  it('opens the picker dialog on Generate PDF click', async () => {
    const user = userEvent.setup();
    renderWithProviders(
      <PageRenderButton page={makePage({ pdf_file_path: null })} challengeId={CHALLENGE_ID} />,
    );

    // Picker is closed initially — its title is not in the DOM.
    expect(
      screen.queryByRole('heading', { name: /choose pdf style/i }),
    ).not.toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: /generate pdf/i }));

    // Modal opens — heading + 3 variant buttons (each ARIA-labelled).
    expect(
      await screen.findByRole('heading', { name: /choose pdf style/i }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole('button', { name: /choose default style/i }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole('button', { name: /choose corporate style/i }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole('button', { name: /choose elegant style/i }),
    ).toBeInTheDocument();
  });

  it('opens the picker on Change style click when a PDF already exists', async () => {
    const user = userEvent.setup();
    renderWithProviders(
      <PageRenderButton
        page={makePage({ pdf_file_path: '/storage/page.pdf' })}
        challengeId={CHALLENGE_ID}
      />,
    );

    await user.click(screen.getByRole('button', { name: /change style/i }));

    expect(
      await screen.findByRole('heading', { name: /choose pdf style/i }),
    ).toBeInTheDocument();
  });

  it('fires the render mutation with the picked variant', async () => {
    const captured: Array<Record<string, unknown> | null> = [];
    server.use(
      http.post(`http://localhost/api/v1/pages/${PAGE_ID}/render`, async ({ request }) => {
        // The body may be empty or carry pdf_variant — record it so the
        // assertion can prove the picker threaded the variant through.
        let body: Record<string, unknown> | null = null;
        try {
          body = (await request.json()) as Record<string, unknown>;
        } catch {
          body = null;
        }
        captured.push(body);
        return HttpResponse.json(
          makePage({ pdf_file_path: `/storage/${PAGE_ID}.pdf` }),
        );
      }),
    );

    const user = userEvent.setup();
    renderWithProviders(
      <PageRenderButton page={makePage({ pdf_file_path: null })} challengeId={CHALLENGE_ID} />,
    );

    await user.click(screen.getByRole('button', { name: /generate pdf/i }));
    await user.click(
      await screen.findByRole('button', { name: /choose corporate style/i }),
    );

    // Give the mutation a microtask tick to resolve.
    await new Promise((r) => setTimeout(r, 50));

    expect(captured.length).toBe(1);
    expect(captured[0]).toEqual({ pdf_variant: 'corporate' });
  });
});
