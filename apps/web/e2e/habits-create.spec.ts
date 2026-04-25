// E2E: create-template happy path against the live Daymark stack.
//
// PRECONDITION: this spec assumes the full Docker stack (db + api + web) is
// running on localhost:3000 / localhost:8000. Run `sudo make rebuild` before
// `pnpm --filter @daymark/web e2e` if it isn't already up. Playwright's
// webServer config will reuse the running Next dev server when present.
//
// Flow: navigate to /habits → click "New template" → fill name/title (paper
// size + language use schema defaults) → submit → assert the user is sent to
// /habits/<id> (router.push in CreateTemplateDialog) and the new template's
// title is rendered as the page heading.
//
// Why a unique name per run: /habits POST validates `name` uniqueness server
// side. Using Date.now() lets the suite re-run without `make reset-db`.

import { expect, test } from '@playwright/test';

test.describe('habits create flow', () => {
  test('user creates a template and lands on its detail page', async ({
    page,
  }) => {
    const uniqueName = `e2e-${Date.now()}`;
    const title = `E2E Template ${uniqueName}`;

    await page.goto('/habits');

    // Header CTA — uses the default trigger ("New template") rendered by
    // CreateTemplateDialog when no `trigger` prop is provided.
    await page.getByRole('button', { name: 'New template' }).click();

    // Dialog opens — fill the two required fields. paper_size and language
    // come pre-selected (A4 / es) per the dialog's defaultValues.
    await page.getByLabel('Name').fill(uniqueName);
    await page.getByLabel('Title').fill(title);

    // Submit — the dialog's submit button is also labelled "Create".
    await page.getByRole('button', { name: 'Create' }).click();

    // After successful create, the dialog calls router.push(`/habits/${id}`).
    // We don't know the id ahead of time, so we wait for the URL to change.
    await page.waitForURL(/\/habits\/[^/]+$/);

    // The detail page renders the template title as the heading.
    await expect(
      page.getByRole('heading', { name: title }),
    ).toBeVisible();
  });
});
