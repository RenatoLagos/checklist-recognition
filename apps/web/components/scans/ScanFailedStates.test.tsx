// Component test — ScanFailedStates.
//
// Asserts:
//   1. Each known reason renders the right title + body.
//   2. Retry button calls onRetry.
//   3. cv_no_signal renders the secondary "Revisar manualmente" button when
//      onReviewManually is provided; other reasons do NOT.

import { describe, it, expect, vi } from 'vitest';

import { renderWithProviders, screen, userEvent } from '@/lib/test-utils';
import { ScanFailedStates } from './ScanFailedStates';

describe('ScanFailedStates', () => {
  it('renders qr_not_detected copy', () => {
    renderWithProviders(
      <ScanFailedStates error="qr_not_detected" onRetry={() => {}} />,
    );
    expect(screen.getByText(/no se encontró el código qr/i)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /probar de nuevo/i })).toBeInTheDocument();
  });

  it('renders qr_unknown_page copy', () => {
    renderWithProviders(
      <ScanFailedStates error="qr_unknown_page" onRetry={() => {}} />,
    );
    expect(
      screen.getByText(/no está asociada a tu cuenta/i),
    ).toBeInTheDocument();
  });

  it('renders cv_no_signal with secondary button when onReviewManually is provided', () => {
    renderWithProviders(
      <ScanFailedStates
        error="cv_no_signal"
        onRetry={() => {}}
        onReviewManually={() => {}}
      />,
    );
    expect(screen.getByText(/no se pudieron leer los checkboxes/i)).toBeInTheDocument();
    expect(
      screen.getByRole('button', { name: /revisar manualmente/i }),
    ).toBeInTheDocument();
  });

  it('does NOT render the secondary button without onReviewManually', () => {
    renderWithProviders(
      <ScanFailedStates error="cv_no_signal" onRetry={() => {}} />,
    );
    expect(
      screen.queryByRole('button', { name: /revisar manualmente/i }),
    ).not.toBeInTheDocument();
  });

  it('renders a generic fallback for unknown error codes', () => {
    renderWithProviders(<ScanFailedStates error="weird_unknown" onRetry={() => {}} />);
    expect(screen.getByText(/falló el escaneo/i)).toBeInTheDocument();
  });

  it('calls onRetry when the retry button is clicked', async () => {
    const onRetry = vi.fn();
    renderWithProviders(
      <ScanFailedStates error="qr_not_detected" onRetry={onRetry} />,
    );
    const user = userEvent.setup();
    await user.click(screen.getByRole('button', { name: /probar de nuevo/i }));
    expect(onRetry).toHaveBeenCalledTimes(1);
  });
});
