// Component test — CreateTemplateDialog.
//
// Two paths:
//   1. Empty submit → zod surfaces "Name is required" / "Title is required"
//      via FormMessage.
//   2. Valid submit → MSW POST /templates handler is hit; dialog closes
//      (the trigger button reappears as the only role=button); router.push
//      is called with the new template id.
//
// `next/navigation` is mocked because the dialog calls `useRouter()` — that
// hook throws outside a Next App Router runtime. Mocking is the standard
// vitest pattern; we don't need a real router for these assertions.

import { describe, it, expect, vi } from 'vitest';
import { http, HttpResponse } from 'msw';

import { renderWithProviders, screen, userEvent } from '@/lib/test-utils';
import { CreateTemplateDialog } from './CreateTemplateDialog';
import { server } from '../../vitest.setup';

const pushMock = vi.fn();
vi.mock('next/navigation', () => ({
  useRouter: () => ({
    push: pushMock,
    replace: vi.fn(),
    back: vi.fn(),
    forward: vi.fn(),
    refresh: vi.fn(),
    prefetch: vi.fn(),
  }),
  usePathname: () => '/',
  useSearchParams: () => new URLSearchParams(),
}));

describe('CreateTemplateDialog', () => {
  it('shows zod errors when submitted empty', async () => {
    const user = userEvent.setup();
    renderWithProviders(<CreateTemplateDialog />);

    // Open the dialog.
    await user.click(screen.getByRole('button', { name: /new template/i }));

    // Click "Create" without filling the form.
    const submit = await screen.findByRole('button', { name: /^create$/i });
    await user.click(submit);

    expect(await screen.findByText(/name is required/i)).toBeInTheDocument();
    expect(await screen.findByText(/title is required/i)).toBeInTheDocument();
  });

  it('POSTs to /templates and closes the dialog on valid submit', async () => {
    pushMock.mockClear();
    let capturedBody: Record<string, unknown> | null = null;

    server.use(
      http.post('http://localhost/api/v1/templates', async ({ request }) => {
        capturedBody = (await request.json()) as Record<string, unknown>;
        return HttpResponse.json(
          {
            id: 'tpl-new-1',
            name: capturedBody.name,
            title: capturedBody.title,
            subtitle: null,
            version: 1,
            paper_size: capturedBody.paper_size,
            language: capturedBody.language,
            layout_config: null,
            pdf_variant: capturedBody.pdf_variant ?? 'default',
            created_at: '2026-04-25T00:00:00Z',
            updated_at: '2026-04-25T00:00:00Z',
            is_active: true,
          },
          { status: 201 },
        );
      }),
    );

    const user = userEvent.setup();
    renderWithProviders(<CreateTemplateDialog />);

    await user.click(screen.getByRole('button', { name: /new template/i }));

    await user.type(
      await screen.findByLabelText(/^name$/i),
      'morning-routine',
    );
    await user.type(screen.getByLabelText(/^title$/i), 'Morning routine');

    await user.click(screen.getByRole('button', { name: /^create$/i }));

    // Wait for the dialog to close — the only button left is the trigger.
    await screen.findByRole('button', { name: /new template/i });

    expect(capturedBody).not.toBeNull();
    expect(capturedBody!.name).toBe('morning-routine');
    expect(capturedBody!.title).toBe('Morning routine');
    // The form deliberately does NOT expose a variant picker — the user
    // picks the design at render-time via PdfVariantPickerDialog. The
    // dialog still sends ``pdf_variant: 'default'`` to satisfy the
    // server's TemplateCreate wire contract; the user's real choice is
    // applied later on every render and persisted back onto the
    // template row by the API.
    expect(capturedBody!.pdf_variant).toBe('default');
    expect(pushMock).toHaveBeenCalledWith('/habits/tpl-new-1');
  });
});
