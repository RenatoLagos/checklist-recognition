// Smoke test for the global ScanFab.
//
// Two assertions:
//   1. On a regular route (e.g. `/habits`) the FAB renders with the
//      correct href + aria label.
//   2. On the Quick Scan route itself (`/scan`) the FAB hides — we
//      don't want a "go to capture" button stacked on top of the
//      capture UI.

import { describe, expect, it, vi } from 'vitest';

import { renderWithProviders, screen } from '@/lib/test-utils';
import { ScanFab } from './ScanFab';

const pathnameMock = vi.fn(() => '' as string | null);

vi.mock('next/navigation', () => ({
  usePathname: () => pathnameMock(),
}));

describe('ScanFab', () => {
  it('renders a link to /scan on regular routes', () => {
    pathnameMock.mockReturnValue('/habits');
    renderWithProviders(<ScanFab />);
    const link = screen.getByTestId('scan-fab');
    expect(link).toBeInTheDocument();
    expect(link).toHaveAttribute('href', '/scan');
    // Accessible label (sr-only span + aria-label both present).
    expect(link).toHaveAccessibleName('Escanear página');
  });

  it('hides itself on the /scan route', () => {
    pathnameMock.mockReturnValue('/scan');
    renderWithProviders(<ScanFab />);
    expect(screen.queryByTestId('scan-fab')).not.toBeInTheDocument();
  });

  it('hides itself on nested children of /scan', () => {
    pathnameMock.mockReturnValue('/scan/some-future-subroute');
    renderWithProviders(<ScanFab />);
    expect(screen.queryByTestId('scan-fab')).not.toBeInTheDocument();
  });
});
