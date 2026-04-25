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
    // pdf_variant defaults to 'default' when the user doesn't touch the
    // select — this is the contract that keeps ADR-019 compatible with
    // existing flows that don't know variants exist.
    expect(capturedBody!.pdf_variant).toBe('default');
    expect(pushMock).toHaveBeenCalledWith('/habits/tpl-new-1');
  });

  it('exposes all 3 PDF design variants in the Select', async () => {
    const user = userEvent.setup();
    renderWithProviders(<CreateTemplateDialog />);

    await user.click(screen.getByRole('button', { name: /new template/i }));

    // Open the variant select. The trigger has the visible label "PDF design"
    // tied via FormItem, and the value-display defaults to "Default".
    const variantTrigger = await screen.findByRole('combobox', {
      name: /pdf design/i,
    });
    await user.click(variantTrigger);

    // Each option lives in a SelectContent listbox once opened. Match by
    // accessible name (label text), which Radix flattens from the children.
    expect(
      await screen.findByRole('option', { name: /default/i }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole('option', { name: /corporate/i }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole('option', { name: /elegant/i }),
    ).toBeInTheDocument();
  });

  it('submits with the selected pdf_variant when the user changes it', async () => {
    pushMock.mockClear();
    let capturedBody: Record<string, unknown> | null = null;

    server.use(
      http.post('http://localhost/api/v1/templates', async ({ request }) => {
        capturedBody = (await request.json()) as Record<string, unknown>;
        return HttpResponse.json(
          {
            id: 'tpl-corp-1',
            name: capturedBody.name,
            title: capturedBody.title,
            subtitle: null,
            version: 1,
            paper_size: capturedBody.paper_size,
            language: capturedBody.language,
            layout_config: null,
            pdf_variant: capturedBody.pdf_variant,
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

    await user.type(await screen.findByLabelText(/^name$/i), 'corp-routine');
    await user.type(screen.getByLabelText(/^title$/i), 'Corp routine');

    // Switch the variant to corporate.
    await user.click(
      await screen.findByRole('combobox', { name: /pdf design/i }),
    );
    await user.click(
      await screen.findByRole('option', { name: /corporate/i }),
    );

    await user.click(screen.getByRole('button', { name: /^create$/i }));

    await screen.findByRole('button', { name: /new template/i });

    expect(capturedBody).not.toBeNull();
    expect(capturedBody!.pdf_variant).toBe('corporate');
    expect(pushMock).toHaveBeenCalledWith('/habits/tpl-corp-1');
  });
});
