// Component test — TemplateItemsList add-item form.
//
// Pins the wire contract: when the user adds an item with a custom
// weekdays mask, the POST body MUST carry that mask. The default
// "all-on" submission path is also pinned so a user who never
// touches the toggle row gets ``weekdays_mask: 127`` (matches the
// server's column-level default).

import { describe, it, expect } from 'vitest';
import { http, HttpResponse } from 'msw';

import {
  renderWithProviders,
  screen,
  userEvent,
  waitFor,
} from '@/lib/test-utils';
import { server } from '../../vitest.setup';

import { TemplateItemsList } from './TemplateItemsList';

describe('TemplateItemsList — add item with weekdays_mask', () => {
  const TEMPLATE_ID = 'tpl-1';

  it('sends weekdays_mask=127 by default (all days on)', async () => {
    let captured: Record<string, unknown> | null = null;

    server.use(
      http.post(
        `http://localhost/api/v1/templates/${TEMPLATE_ID}/items`,
        async ({ request }) => {
          captured = (await request.json()) as Record<string, unknown>;
          return HttpResponse.json(
            {
              id: 'item-new-1',
              label: captured.label,
              description: null,
              position_index: 0,
              roi_config: {},
              is_required: false,
              is_active: true,
              weekdays_mask: captured.weekdays_mask ?? 127,
            },
            { status: 201 },
          );
        },
      ),
    );

    const user = userEvent.setup();
    renderWithProviders(
      <TemplateItemsList templateId={TEMPLATE_ID} items={[]} />,
    );

    await user.type(screen.getByLabelText(/^label$/i), 'GYM');
    await user.click(screen.getByRole('button', { name: /^add item$/i }));

    await waitFor(() => {
      expect(captured).not.toBeNull();
    });
    expect(captured!.label).toBe('GYM');
    // Default mask = 127 (all 7 bits set) — every legacy item that
    // never touches the toggle row arrives at the server with this
    // exact value, equivalent to the column-level default.
    expect(captured!.weekdays_mask).toBe(127);
  });

  it('sends the chosen weekdays_mask when the user toggles bits off', async () => {
    let captured: Record<string, unknown> | null = null;

    server.use(
      http.post(
        `http://localhost/api/v1/templates/${TEMPLATE_ID}/items`,
        async ({ request }) => {
          captured = (await request.json()) as Record<string, unknown>;
          return HttpResponse.json(
            {
              id: 'item-new-2',
              label: captured.label,
              description: null,
              position_index: 0,
              roi_config: {},
              is_required: false,
              is_active: true,
              weekdays_mask: captured.weekdays_mask ?? 127,
            },
            { status: 201 },
          );
        },
      ),
    );

    const user = userEvent.setup();
    renderWithProviders(
      <TemplateItemsList templateId={TEMPLATE_ID} items={[]} />,
    );

    await user.type(screen.getByLabelText(/^label$/i), 'Mon-Wed-Fri');
    // Start at all-on (127). Toggle off Tuesday, Thursday, Saturday,
    // Sunday — leaves Mon (bit 0), Wed (bit 2), Fri (bit 4) =
    // 1 + 4 + 16 = 21.
    await user.click(screen.getByLabelText('Martes'));
    await user.click(screen.getByLabelText('Jueves'));
    await user.click(screen.getByLabelText('Sábado'));
    await user.click(screen.getByLabelText('Domingo'));
    await user.click(screen.getByRole('button', { name: /^add item$/i }));

    await waitFor(() => {
      expect(captured).not.toBeNull();
    });
    expect(captured!.label).toBe('Mon-Wed-Fri');
    expect(captured!.weekdays_mask).toBe(21);
  });
});
