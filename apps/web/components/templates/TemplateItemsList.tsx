// TemplateItemsList — section for template items: sorted list + add-item
// form + up/down reorder buttons.
//
// Rendering contract:
//   - Items are sorted by position_index ASC before render. The server
//     accepts ties but the UI needs a stable order, so we break ties by id
//     to keep the React keys stable across re-renders.
//   - Each row is keyed by item.id so RHF state in TemplateItemRow survives
//     reorder re-renders (we want the row you were editing to keep its
//     dirty state when a neighbor is reordered).
//   - Empty state is a CTA-ish card: "No items yet" + "Add your first item".
//
// Checkbox-only invariant (ADR-039): the add-item form has no `type`
// selector. Every item created here is implicitly a checkbox.
//
// Reorder (ADR-012, full-reorder):
//   - The server's POST /items/reorder endpoint REQUIRES the full payload
//     (every active item id + its new position_index). A partial payload
//     returns 422.
//   - The up/down arrows call `reorderAdjacent(i, j)` which builds the
//     COMPLETE list with indexes 0..n-1 and swaps the two adjacent rows.
//   - While the reorder mutation is pending we disable every arrow to
//     prevent the user queuing a conflicting swap.
//
// Add-item form:
//   - Own RHF form (consistent with ADR-018). On submit we POST and on
//     success the hook invalidates the detail query, which re-populates
//     this component from the server — we then clear the form.

'use client';

import { zodResolver } from '@hookform/resolvers/zod';
import { useForm, type SubmitHandler } from 'react-hook-form';

import { TemplateItemRow } from '@/components/templates/TemplateItemRow';
import { WeekdayToggleRow } from '@/components/templates/WeekdayToggleRow';
import { Button } from '@/components/ui/button';
import { Card, CardContent } from '@/components/ui/card';
import {
  Form,
  FormControl,
  FormField,
  FormItem,
  FormLabel,
  FormMessage,
} from '@/components/ui/form';
import { Input } from '@/components/ui/input';
import type { TemplateItemRead } from '@/lib/api/hooks/useTemplateItems';
import {
  useCreateTemplateItem,
  useReorderTemplateItems,
} from '@/lib/api/hooks/useTemplateItems';
import type { components } from '@/lib/api/schema';
import {
  WEEKDAYS_MASK_ALL,
  templateItemCreateSchema,
  type TemplateItemCreateInput,
} from '@/lib/schemas/templateItem';

type TemplateItemCreateBody = components['schemas']['TemplateItemCreate'];

type Props = {
  templateId: string;
  items: TemplateItemRead[];
};

function sortItems(items: TemplateItemRead[]): TemplateItemRead[] {
  return [...items].sort((a, b) => {
    if (a.position_index !== b.position_index) {
      return a.position_index - b.position_index;
    }
    return a.id.localeCompare(b.id);
  });
}

export function TemplateItemsList({ templateId, items }: Props) {
  const sorted = sortItems(items);
  const reorder = useReorderTemplateItems(templateId);
  const create = useCreateTemplateItem(templateId);

  const addForm = useForm<TemplateItemCreateInput>({
    resolver: zodResolver(templateItemCreateSchema),
    defaultValues: {
      label: '',
      description: '',
      is_required: false,
      // Start with every weekday on — same as the server's
      // column-level default. The user toggles bits off to skip days.
      weekdays_mask: WEEKDAYS_MASK_ALL,
    },
  });

  const swap = (i: number, j: number) => {
    if (i < 0 || j < 0 || i >= sorted.length || j >= sorted.length) return;
    // Build the FULL payload with normalized positions 0..n-1.
    const positions = sorted.map((item) => item.id);
    [positions[i], positions[j]] = [positions[j], positions[i]];
    const payload = {
      items: positions.map((id, idx) => ({ id, position_index: idx })),
    };
    reorder.mutate(payload);
  };

  const onAdd: SubmitHandler<TemplateItemCreateInput> = async (values) => {
    const body: TemplateItemCreateBody = {
      label: values.label,
      description:
        values.description && values.description.length > 0
          ? values.description
          : null,
      is_required: values.is_required ?? false,
      // Always send the chosen mask. ``WEEKDAYS_MASK_ALL`` (127) is
      // the same value the server's column default applies, so a
      // user who never touches the toggle row gets a wire payload
      // identical to the legacy create flow.
      weekdays_mask: values.weekdays_mask ?? WEEKDAYS_MASK_ALL,
    };
    try {
      await create.mutateAsync(body);
      addForm.reset({
        label: '',
        description: '',
        is_required: false,
        weekdays_mask: WEEKDAYS_MASK_ALL,
      });
    } catch {
      // Hook toasts.
    }
  };

  return (
    <section className="grid gap-4">
      <div className="flex items-center justify-between">
        <h2 className="font-heading text-lg font-semibold tracking-tight">
          Items
        </h2>
        <span className="text-sm text-muted-foreground">
          {sorted.length} {sorted.length === 1 ? 'item' : 'items'}
        </span>
      </div>

      {sorted.length === 0 ? (
        <Card>
          <CardContent className="flex flex-col items-center gap-2 py-8 text-center">
            <p className="font-medium">No items yet</p>
            <p className="max-w-sm text-sm text-muted-foreground">
              Add your first item below to start laying out this template.
            </p>
          </CardContent>
        </Card>
      ) : (
        <div className="grid gap-3">
          {sorted.map((item, i) => (
            <TemplateItemRow
              key={item.id}
              templateId={templateId}
              item={item}
              canMoveUp={i > 0}
              canMoveDown={i < sorted.length - 1}
              onMoveUp={() => swap(i, i - 1)}
              onMoveDown={() => swap(i, i + 1)}
              reordering={reorder.isPending}
            />
          ))}
        </div>
      )}

      {/* Add-item form */}
      <Card>
        <CardContent className="py-5">
          <h3 className="mb-3 text-sm font-medium">Add item</h3>
          <Form {...addForm}>
            <form
              onSubmit={addForm.handleSubmit(onAdd)}
              className="grid gap-3"
              noValidate
            >
              <FormField
                control={addForm.control}
                name="label"
                render={({ field }) => (
                  <FormItem>
                    <FormLabel>Label</FormLabel>
                    <FormControl>
                      <Input placeholder="Agua 2L" {...field} />
                    </FormControl>
                    <FormMessage />
                  </FormItem>
                )}
              />

              <FormField
                control={addForm.control}
                name="weekdays_mask"
                render={({ field }) => (
                  <FormItem className="flex flex-col">
                    <FormLabel className="mb-2">Días</FormLabel>
                    <FormControl>
                      <WeekdayToggleRow
                        idPrefix="add-item"
                        value={field.value ?? WEEKDAYS_MASK_ALL}
                        onChange={(mask) => field.onChange(mask)}
                        disabled={create.isPending}
                      />
                    </FormControl>
                    <FormMessage />
                  </FormItem>
                )}
              />

              <div className="flex items-center justify-end">
                <Button type="submit" disabled={create.isPending}>
                  {create.isPending ? 'Adding…' : 'Add item'}
                </Button>
              </div>
            </form>
          </Form>
        </CardContent>
      </Card>
    </section>
  );
}
