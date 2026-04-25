import { describe, it, expect } from 'vitest';
import { renderWithProviders, screen } from '@/lib/test-utils';

describe('renderWithProviders smoke', () => {
  it('renders children inside the test providers', () => {
    renderWithProviders(<div>hi</div>);
    expect(screen.getByText('hi')).toBeInTheDocument();
  });
});
