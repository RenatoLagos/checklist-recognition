// Component test — ScanReview.
//
// Asserts:
//   1. Renders one row per active template_item (every item is implicitly
//      a checkbox per ADR-039; only `is_active=false` filters out).
//   2. Each row shows the CV-decoded chip + confidence chip + checkbox.
//   3. Click Confirm → onConfirm called with the assembled payload (uses
//      the user's edited values, not just the CV defaults).

import { describe, it, expect, vi } from 'vitest';

import { renderWithProviders, screen, userEvent } from '@/lib/test-utils';
import { ScanReview } from './ScanReview';
import type { components } from '@/lib/api/schema';
import type { ScanReadResponse } from '@/lib/api/hooks/useScans';

type TemplateItemRead = components['schemas']['TemplateItemRead'];

const BOOL_ID_1 = '11111111-1111-1111-1111-111111111111';
const BOOL_ID_2 = '22222222-2222-2222-2222-222222222222';
const HIDDEN_ID = '33333333-3333-3333-3333-333333333333';
const PAGE_ID = '44444444-4444-4444-4444-444444444444';
const SCAN_ID = '55555555-5555-5555-5555-555555555555';
const TEMPLATE_ID = '66666666-6666-6666-6666-666666666666';

function makeItem(overrides: Partial<TemplateItemRead>): TemplateItemRead {
  return {
    id: BOOL_ID_1,
    template_id: TEMPLATE_ID,
    label: 'Item',
    description: null,
    is_required: false,
    is_active: true,
    position_index: 0,
    created_at: '2026-04-25T00:00:00Z',
    updated_at: '2026-04-25T00:00:00Z',
    ...overrides,
  } as TemplateItemRead;
}

function makeScan(overrides: Partial<ScanReadResponse> = {}): ScanReadResponse {
  return {
    scan_id: SCAN_ID,
    processing_status: 'completed',
    raw_cv: {
      [BOOL_ID_1]: { value: 'filled', confidence: 0.92 },
      [BOOL_ID_2]: { value: 'empty', confidence: 0.81 },
    },
    error: null,
    page_instance_id: PAGE_ID,
    created_at: '2026-04-25T00:00:00Z',
    processed_at: '2026-04-25T00:00:01Z',
    ...overrides,
  } as ScanReadResponse;
}

describe('ScanReview', () => {
  it('renders one row per active template_item, hiding inactive items', () => {
    const items: TemplateItemRead[] = [
      makeItem({ id: BOOL_ID_1, label: 'Drink water', position_index: 0 }),
      makeItem({ id: BOOL_ID_2, label: 'Stretch', position_index: 1 }),
      makeItem({
        id: HIDDEN_ID,
        label: 'Old item',
        is_active: false,
        position_index: 2,
      }),
    ];

    renderWithProviders(
      <ScanReview
        scan={makeScan()}
        templateItems={items}
        onConfirm={() => {}}
      />,
    );

    const rows = screen.getAllByTestId('scan-review-row');
    expect(rows).toHaveLength(2);
    expect(screen.getByText('Drink water')).toBeInTheDocument();
    expect(screen.getByText('Stretch')).toBeInTheDocument();
    expect(screen.queryByText('Old item')).not.toBeInTheDocument();
  });

  it('shows CV-decoded chips and pre-fills checkboxes from raw_cv', () => {
    const items: TemplateItemRead[] = [
      makeItem({ id: BOOL_ID_1, label: 'Drink water', position_index: 0 }),
      makeItem({ id: BOOL_ID_2, label: 'Stretch', position_index: 1 }),
    ];

    renderWithProviders(
      <ScanReview
        scan={makeScan()}
        templateItems={items}
        onConfirm={() => {}}
      />,
    );

    // The 'filled' chip ("Marcado") should appear at least once for BOOL_ID_1.
    expect(screen.getAllByText('Marcado').length).toBeGreaterThan(0);
    expect(screen.getAllByText('Vacío').length).toBeGreaterThan(0);
    // Confidence chips render as "Confianza 92%".
    expect(screen.getByText(/confianza 92%/i)).toBeInTheDocument();
    expect(screen.getByText(/confianza 81%/i)).toBeInTheDocument();
  });

  it('confirms with the user-edited payload, not just CV defaults', async () => {
    const items: TemplateItemRead[] = [
      makeItem({ id: BOOL_ID_1, label: 'Drink water', position_index: 0 }),
      makeItem({ id: BOOL_ID_2, label: 'Stretch', position_index: 1 }),
    ];
    const onConfirm = vi.fn();

    renderWithProviders(
      <ScanReview
        scan={makeScan()}
        templateItems={items}
        onConfirm={onConfirm}
      />,
    );

    // CV says BOOL_ID_1 = filled (default true), BOOL_ID_2 = empty (default
    // false). Toggle the second one, leave the first.
    const stretchCheckbox = screen.getByRole('checkbox', { name: 'Stretch' });
    const user = userEvent.setup();
    await user.click(stretchCheckbox);

    await user.click(screen.getByRole('button', { name: /confirmar resultados/i }));

    expect(onConfirm).toHaveBeenCalledTimes(1);
    const [values, deleteImage] = onConfirm.mock.calls[0]!;
    expect(values).toEqual([
      { template_item_id: BOOL_ID_1, value_bool: true },
      { template_item_id: BOOL_ID_2, value_bool: true },
    ]);
    expect(deleteImage).toBe(false);
  });

  it('renders an empty-state card when the template has no active items', () => {
    const items: TemplateItemRead[] = [
      makeItem({ id: HIDDEN_ID, label: 'Old item', is_active: false }),
    ];

    renderWithProviders(
      <ScanReview scan={makeScan()} templateItems={items} onConfirm={() => {}} />,
    );

    expect(screen.getByText(/no hay ítems para revisar/i)).toBeInTheDocument();
  });
});
