// Component tests — WeekdayToggleRow.
//
// Pin the bit-toggle math against the locked convention:
//   bit 0 = Monday (L)  →  toggling "L" on a fresh mask=0 yields mask=1.
//   Toggling the same button again yields mask=0 (XOR semantics).
//   Each toggle is independent: flipping bit 5 leaves bits 0..4 and bit 6
//   untouched.
//
// Also assert the all-on default (127) renders every button as visually
// active per the wire contract.

import { describe, it, expect, vi } from 'vitest';

import { renderWithProviders, screen, userEvent } from '@/lib/test-utils';

import { WeekdayToggleRow } from './WeekdayToggleRow';

describe('WeekdayToggleRow', () => {
  it('renders 7 buttons labeled L M M J V S D', () => {
    renderWithProviders(<WeekdayToggleRow value={0} onChange={() => {}} />);

    // The buttons sit inside a role="group" wrapper; query by the
    // accessible role "button" to count exactly seven of them.
    const buttons = screen.getAllByRole('button');
    expect(buttons).toHaveLength(7);

    // Spanish day-name aria-labels — the visible `L M M J V S D`
    // letters collide on M (Martes/Miércoles), so the unique
    // accessible name is what tooling sees.
    expect(screen.getByLabelText('Lunes')).toBeInTheDocument();
    expect(screen.getByLabelText('Martes')).toBeInTheDocument();
    expect(screen.getByLabelText('Miércoles')).toBeInTheDocument();
    expect(screen.getByLabelText('Jueves')).toBeInTheDocument();
    expect(screen.getByLabelText('Viernes')).toBeInTheDocument();
    expect(screen.getByLabelText('Sábado')).toBeInTheDocument();
    expect(screen.getByLabelText('Domingo')).toBeInTheDocument();
  });

  it('marks every button pressed when value=127 (all-on default)', () => {
    renderWithProviders(
      <WeekdayToggleRow value={127} onChange={() => {}} />,
    );

    const buttons = screen.getAllByRole('button');
    for (const btn of buttons) {
      expect(btn).toHaveAttribute('aria-pressed', 'true');
    }
  });

  it('marks every button NOT pressed when value=0', () => {
    renderWithProviders(<WeekdayToggleRow value={0} onChange={() => {}} />);

    const buttons = screen.getAllByRole('button');
    for (const btn of buttons) {
      expect(btn).toHaveAttribute('aria-pressed', 'false');
    }
  });

  it('toggles Monday (bit 0): 0 → 1 on first click', async () => {
    const onChange = vi.fn();
    const user = userEvent.setup();
    renderWithProviders(
      <WeekdayToggleRow value={0} onChange={onChange} />,
    );

    await user.click(screen.getByLabelText('Lunes'));
    // bit 0 set → mask = 0b0000001 = 1
    expect(onChange).toHaveBeenCalledWith(1);
  });

  it('toggles Monday off when already on: 1 → 0', async () => {
    const onChange = vi.fn();
    const user = userEvent.setup();
    renderWithProviders(
      <WeekdayToggleRow value={1} onChange={onChange} />,
    );

    await user.click(screen.getByLabelText('Lunes'));
    // bit 0 cleared → mask = 0
    expect(onChange).toHaveBeenCalledWith(0);
  });

  it('toggles Wednesday (bit 2): 0 → 4 on first click', async () => {
    const onChange = vi.fn();
    const user = userEvent.setup();
    renderWithProviders(
      <WeekdayToggleRow value={0} onChange={onChange} />,
    );

    // Two buttons share the visible "M" letter, but only one carries
    // the `Miércoles` aria-label — that's the unambiguous query.
    await user.click(screen.getByLabelText('Miércoles'));
    expect(onChange).toHaveBeenCalledWith(4);
  });

  it('preserves other bits when toggling one (XOR semantics)', async () => {
    const onChange = vi.fn();
    const user = userEvent.setup();
    // Mon + Wed + Fri = 0b0010101 = 21.
    renderWithProviders(
      <WeekdayToggleRow value={21} onChange={onChange} />,
    );

    // Toggling Friday (bit 4 = 16) clears it; Mon + Wed (=5) remain.
    await user.click(screen.getByLabelText('Viernes'));
    expect(onChange).toHaveBeenCalledWith(5);
  });

  it('toggles Sunday (bit 6): 0 → 64', async () => {
    const onChange = vi.fn();
    const user = userEvent.setup();
    renderWithProviders(
      <WeekdayToggleRow value={0} onChange={onChange} />,
    );

    await user.click(screen.getByLabelText('Domingo'));
    expect(onChange).toHaveBeenCalledWith(64);
  });

  it('renders disabled buttons when disabled=true', () => {
    renderWithProviders(
      <WeekdayToggleRow value={127} onChange={() => {}} disabled />,
    );

    for (const btn of screen.getAllByRole('button')) {
      expect(btn).toBeDisabled();
    }
  });

  it('does not call onChange when a disabled button is clicked', async () => {
    const onChange = vi.fn();
    const user = userEvent.setup();
    renderWithProviders(
      <WeekdayToggleRow value={0} onChange={onChange} disabled />,
    );

    await user.click(screen.getByLabelText('Lunes'));
    expect(onChange).not.toHaveBeenCalled();
  });
});
