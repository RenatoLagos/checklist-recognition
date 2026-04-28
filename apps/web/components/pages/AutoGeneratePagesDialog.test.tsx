// Component test — AutoGeneratePagesDialog (post-M10 follow-up).
//
// Three scenarios cover the locked UX contract:
//
//  1. Renders the count input + "Next day to generate: Day X" helper
//     when opened with a non-empty unusedDays array.
//  2. Submits with the user's count value (POSTs the right body).
//  3. Shows the "challenge already full" copy when unusedDays is empty
//     and disables the submit button.

import { describe, it, expect } from 'vitest';
import { http, HttpResponse } from 'msw';

import { renderWithProviders, screen, userEvent } from '@/lib/test-utils';
import { AutoGeneratePagesDialog } from './AutoGeneratePagesDialog';
import { server } from '../../vitest.setup';

const CHALLENGE_ID = 'cccccccc-cccc-cccc-cccc-cccccccccccc';

describe('AutoGeneratePagesDialog', () => {
  it('renders the count input and the "next day" helper when opened', async () => {
    const user = userEvent.setup();
    renderWithProviders(
      <AutoGeneratePagesDialog
        challengeId={CHALLENGE_ID}
        unusedDays={[3, 4, 5, 6, 7]}
      />,
    );

    // Trigger button.
    expect(
      screen.getByRole('button', { name: /auto generate/i }),
    ).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: /auto generate/i }));

    // Modal opens — heading + count input + next-day helper.
    expect(
      await screen.findByRole('heading', { name: /auto generate pages/i }),
    ).toBeInTheDocument();
    expect(screen.getByLabelText(/how many days/i)).toBeInTheDocument();
    expect(screen.getByTestId('auto-generate-next-day')).toHaveTextContent(
      /next day to generate: day 3/i,
    );

    // Submit is enabled because there ARE unused days.
    expect(
      screen.getByRole('button', { name: /^generate$/i }),
    ).toBeEnabled();
  });

  it('submits with the user-entered count and POSTs the bulk endpoint', async () => {
    const captured: Array<Record<string, unknown> | null> = [];
    server.use(
      http.post(
        `http://localhost/api/v1/challenges/${CHALLENGE_ID}/pages/auto-generate`,
        async ({ request }) => {
          let body: Record<string, unknown> | null = null;
          try {
            body = (await request.json()) as Record<string, unknown>;
          } catch {
            body = null;
          }
          captured.push(body);
          return HttpResponse.json(
            {
              created_count: 5,
              skipped_count: 0,
              first_created_day: 3,
              last_created_day: 7,
            },
            { status: 201 },
          );
        },
      ),
    );

    const user = userEvent.setup();
    renderWithProviders(
      <AutoGeneratePagesDialog
        challengeId={CHALLENGE_ID}
        unusedDays={[3, 4, 5, 6, 7]}
      />,
    );

    await user.click(screen.getByRole('button', { name: /auto generate/i }));

    const input = await screen.findByLabelText(/how many days/i);
    // Replace the auto-seeded value with an explicit 5.
    await user.clear(input);
    await user.type(input, '5');

    await user.click(screen.getByRole('button', { name: /^generate$/i }));

    // Let the mutation resolve.
    await new Promise((r) => setTimeout(r, 50));

    expect(captured.length).toBe(1);
    expect(captured[0]).toEqual({ count: 5 });
  });

  it('disables submit and surfaces "already full" copy when unusedDays is empty', async () => {
    const user = userEvent.setup();
    renderWithProviders(
      <AutoGeneratePagesDialog
        challengeId={CHALLENGE_ID}
        unusedDays={[]}
        // Match how the parent passes a disabled trigger when the
        // challenge is full — but for this test we still want to
        // open the dialog to inspect the inner copy, so we override
        // the trigger with a non-disabled custom one.
        trigger={<button type="button">Open auto-gen</button>}
      />,
    );

    await user.click(screen.getByRole('button', { name: /open auto-gen/i }));

    expect(screen.getByTestId('auto-generate-next-day')).toHaveTextContent(
      /no remaining days/i,
    );
    expect(
      screen.getByRole('button', { name: /^generate$/i }),
    ).toBeDisabled();
  });
});
