// Component test — PdfVariantPickerDialog.
//
// The picker is "dumb": parent owns open state and the onPick callback.
// Tests cover the four behaviors that matter for the new UX:
//   1. Renders all 3 cards with their copy + image alt text
//   2. Clicking a card invokes onPick(variant)
//   3. isPending=true disables every card
//   4. initialVariant highlights the matching card

import { describe, it, expect, vi } from 'vitest';

import { renderWithProviders, screen, userEvent } from '@/lib/test-utils';
import { PdfVariantPickerDialog } from './PdfVariantPickerDialog';

// next/image rasterizes through a custom server in production, but in
// jsdom it just renders a plain <img>. We assert against the alt text
// (which next/image preserves) so no extra setup is needed.

describe('PdfVariantPickerDialog', () => {
  it('renders all 3 variant cards with labels and previews when open', () => {
    renderWithProviders(
      <PdfVariantPickerDialog
        open
        onOpenChange={() => {}}
        onPick={() => {}}
      />,
    );

    // Header copy.
    expect(
      screen.getByRole('heading', { name: /choose pdf style/i }),
    ).toBeInTheDocument();

    // Each card has a button labelled "Choose <variant> style".
    expect(
      screen.getByRole('button', { name: /choose default style/i }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole('button', { name: /choose corporate style/i }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole('button', { name: /choose elegant style/i }),
    ).toBeInTheDocument();

    // The label text from PDF_VARIANT_LABELS shows up under each preview.
    expect(screen.getByText(/^default$/i)).toBeInTheDocument();
    expect(screen.getByText(/^corporate$/i)).toBeInTheDocument();
    expect(screen.getByText(/^elegant$/i)).toBeInTheDocument();

    // Each card contains an image with the matching alt text.
    expect(screen.getByAltText(/default style preview/i)).toBeInTheDocument();
    expect(screen.getByAltText(/corporate style preview/i)).toBeInTheDocument();
    expect(screen.getByAltText(/elegant style preview/i)).toBeInTheDocument();
  });

  it('calls onPick with the chosen variant when a card is clicked', async () => {
    const onPick = vi.fn();
    const user = userEvent.setup();
    renderWithProviders(
      <PdfVariantPickerDialog
        open
        onOpenChange={() => {}}
        onPick={onPick}
      />,
    );

    await user.click(
      screen.getByRole('button', { name: /choose corporate style/i }),
    );

    expect(onPick).toHaveBeenCalledTimes(1);
    expect(onPick).toHaveBeenCalledWith('corporate');
  });

  it('disables every card while isPending is true', () => {
    renderWithProviders(
      <PdfVariantPickerDialog
        open
        onOpenChange={() => {}}
        onPick={() => {}}
        isPending
      />,
    );

    expect(
      screen.getByRole('button', { name: /choose default style/i }),
    ).toBeDisabled();
    expect(
      screen.getByRole('button', { name: /choose corporate style/i }),
    ).toBeDisabled();
    expect(
      screen.getByRole('button', { name: /choose elegant style/i }),
    ).toBeDisabled();
  });

  it('highlights the initialVariant card with the foreground border', () => {
    renderWithProviders(
      <PdfVariantPickerDialog
        open
        onOpenChange={() => {}}
        onPick={() => {}}
        initialVariant="elegant"
      />,
    );

    const elegantBtn = screen.getByRole('button', {
      name: /choose elegant style/i,
    });
    const defaultBtn = screen.getByRole('button', {
      name: /choose default style/i,
    });

    // We use a thicker / darker border on the highlighted card. The
    // distinguishing class is `border-foreground` (vs. `border-border` on
    // the others). Asserting on className is brittle but cheap, and the
    // alternative (asserting on computed style) is even worse in jsdom.
    expect(elegantBtn.className).toContain('border-foreground');
    expect(defaultBtn.className).toContain('border-border');
  });
});
