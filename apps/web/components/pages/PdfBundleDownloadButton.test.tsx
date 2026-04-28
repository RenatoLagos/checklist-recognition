// Component test — PdfBundleDownloadButton.
//
// Three behaviors that matter for the "Download all" flow:
//   1. Button renders with the right copy + a11y label
//   2. Click opens the PdfVariantPickerDialog
//   3. Clicking a variant card calls window.open with the correct
//      ``/pdf-bundle?pdf_variant=...`` URL (we stub window.open since
//      jsdom can't actually open PDFs)
//   4. The button is DISABLED when pageCount === 0 (no pages to bundle)

import { describe, it, expect, vi, beforeEach } from 'vitest';

import { renderWithProviders, screen, userEvent } from '@/lib/test-utils';
import { PdfBundleDownloadButton } from './PdfBundleDownloadButton';

const CHALLENGE_ID = 'cccccccc-cccc-cccc-cccc-cccccccccccc';

describe('PdfBundleDownloadButton', () => {
  beforeEach(() => {
    // Stub window.open per test — every variant click invokes it
    // synchronously, so the cleanest seam is to mock the global.
    vi.stubGlobal('open', vi.fn());
  });

  it('renders the "Download all" button with an a11y label', () => {
    renderWithProviders(
      <PdfBundleDownloadButton challengeId={CHALLENGE_ID} pageCount={3} />,
    );

    const button = screen.getByRole('button', {
      name: /download all pages as a single pdf/i,
    });
    expect(button).toBeInTheDocument();
    expect(button).toHaveTextContent(/download all/i);
    expect(button).not.toBeDisabled();
  });

  it('disables the button when pageCount is 0', () => {
    renderWithProviders(
      <PdfBundleDownloadButton challengeId={CHALLENGE_ID} pageCount={0} />,
    );

    expect(
      screen.getByRole('button', {
        name: /download all pages as a single pdf/i,
      }),
    ).toBeDisabled();
  });

  it('opens the picker dialog on click', async () => {
    const user = userEvent.setup();
    renderWithProviders(
      <PdfBundleDownloadButton challengeId={CHALLENGE_ID} pageCount={2} />,
    );

    // Picker is closed initially.
    expect(
      screen.queryByRole('heading', { name: /choose pdf style/i }),
    ).not.toBeInTheDocument();

    await user.click(
      screen.getByRole('button', {
        name: /download all pages as a single pdf/i,
      }),
    );

    // Modal opens — heading + 3 variant cards visible.
    expect(
      await screen.findByRole('heading', { name: /choose pdf style/i }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole('button', { name: /choose corporate style/i }),
    ).toBeInTheDocument();
  });

  it('calls window.open with the bundle URL when a variant is picked', async () => {
    const openSpy = vi.fn();
    vi.stubGlobal('open', openSpy);

    const user = userEvent.setup();
    renderWithProviders(
      <PdfBundleDownloadButton challengeId={CHALLENGE_ID} pageCount={5} />,
    );

    // Open the picker.
    await user.click(
      screen.getByRole('button', {
        name: /download all pages as a single pdf/i,
      }),
    );

    // Click the corporate card.
    await user.click(
      await screen.findByRole('button', {
        name: /choose corporate style/i,
      }),
    );

    expect(openSpy).toHaveBeenCalledTimes(1);
    expect(openSpy).toHaveBeenCalledWith(
      `/api/v1/challenges/${CHALLENGE_ID}/pdf-bundle?pdf_variant=corporate`,
      '_self',
    );
  });
});
