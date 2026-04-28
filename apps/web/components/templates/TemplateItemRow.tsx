// TemplateItemRow — a single editable item row in the template detail.
//
// ADR-018 contract (CRITICAL):
//   Each row is its OWN RHF form instance. We deliberately do NOT use
//   useFieldArray on a parent form — that would couple all rows' dirty/valid
//   state and force a single "Save all" button, which contradicts the
//   explicit per-row save UX locked for v1.
//
//   Why per-row forms:
//     - A user editing row 3 does not want to lose edits when they click
//       Delete on row 7.
//     - isDirty is per-row so the Save button only lights up for the row
//       actually changed.
//     - Invalidation is cheap: a single PATCH on one item refetches the
//       template detail (and list, per D9), which re-populates defaultValues
//       via the `key={item.id}` reset we rely on in the parent.
//
// Checkbox-only invariant (ADR-039): the row no longer exposes a `type`
// selector. Every item is implicitly a checkbox; the row only edits the
// label, description, and is_required flag.
//
// Layout:
//   - Left column: drag-handle-style up/down buttons (no dnd-kit dep).
//   - Middle column: label + description + is_required.
//   - Right column: Save + Delete buttons (Delete is the destructive action,
//     gated by a Dialog confirm because AlertDialog is not installed per
//     ADR-017).

'use client';

import { zodResolver } from '@hookform/resolvers/zod';
import { ChevronDown, ChevronUp, Trash2 } from 'lucide-react';
import { useState } from 'react';
import { useForm, type SubmitHandler } from 'react-hook-form';

import { WeekdayToggleRow } from '@/components/templates/WeekdayToggleRow';
import { Button } from '@/components/ui/button';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import {
  Form,
  FormControl,
  FormField,
  FormItem,
  FormLabel,
  FormMessage,
} from '@/components/ui/form';
import { Input } from '@/components/ui/input';
import { Textarea } from '@/components/ui/textarea';
import type { TemplateItemRead } from '@/lib/api/hooks/useTemplateItems';
import {
  useDeleteTemplateItem,
  useUpdateTemplateItem,
} from '@/lib/api/hooks/useTemplateItems';
import type { components } from '@/lib/api/schema';
import {
  WEEKDAYS_MASK_ALL,
  templateItemUpdateSchema,
  type TemplateItemUpdateInput,
} from '@/lib/schemas/templateItem';

type TemplateItemUpdateBody = components['schemas']['TemplateItemUpdate'];

type Props = {
  templateId: string;
  item: TemplateItemRead;
  /** Disable up arrow (first item). */
  canMoveUp: boolean;
  /** Disable down arrow (last item). */
  canMoveDown: boolean;
  onMoveUp: () => void;
  onMoveDown: () => void;
  reordering: boolean;
};

export function TemplateItemRow({
  templateId,
  item,
  canMoveUp,
  canMoveDown,
  onMoveUp,
  onMoveDown,
  reordering,
}: Props) {
  const update = useUpdateTemplateItem(templateId, item.id);
  const del = useDeleteTemplateItem(templateId);
  const [confirmOpen, setConfirmOpen] = useState(false);

  const form = useForm<TemplateItemUpdateInput>({
    resolver: zodResolver(templateItemUpdateSchema),
    defaultValues: {
      label: item.label,
      description: item.description ?? '',
      is_required: item.is_required,
      // Server returns the current mask on TemplateItemRead; legacy
      // rows arrive as 127 (all days) via the column-level default.
      weekdays_mask: item.weekdays_mask ?? WEEKDAYS_MASK_ALL,
    },
  });

  const onSubmit: SubmitHandler<TemplateItemUpdateInput> = async (values) => {
    const body: TemplateItemUpdateBody = {
      label: values.label,
      description:
        values.description && values.description.length > 0
          ? values.description
          : null,
      is_required: values.is_required ?? false,
      // The bitmask is always sent. Sending `127` for an unchanged
      // legacy row is a no-op on the server (matches the column
      // default) and keeps the wire payload uniform across rows.
      weekdays_mask: values.weekdays_mask ?? WEEKDAYS_MASK_ALL,
    };
    try {
      await update.mutateAsync(body);
      form.reset(values);
    } catch {
      // Hook toasts.
    }
  };

  const onConfirmDelete = async () => {
    try {
      await del.mutateAsync(item.id);
      setConfirmOpen(false);
    } catch {
      // Hook toasts; keep the dialog open so the user sees the state.
    }
  };

  const saveDisabled =
    !form.formState.isDirty ||
    update.isPending ||
    form.formState.isSubmitting;

  return (
    <div className="rounded-lg border bg-card p-4">
      <div className="flex gap-3">
        {/* Reorder controls — include the row's label in aria-label so screen
            reader users know WHICH item they're about to move, not just the
            generic direction. */}
        <div className="flex flex-col items-center gap-1 pt-1">
          <Button
            type="button"
            variant="ghost"
            size="icon"
            aria-label={`Move "${item.label}" up`}
            onClick={onMoveUp}
            disabled={!canMoveUp || reordering}
          >
            <ChevronUp className="size-4" aria-hidden />
          </Button>
          <Button
            type="button"
            variant="ghost"
            size="icon"
            aria-label={`Move "${item.label}" down`}
            onClick={onMoveDown}
            disabled={!canMoveDown || reordering}
          >
            <ChevronDown className="size-4" aria-hidden />
          </Button>
        </div>

        {/* Form */}
        <div className="flex-1">
          <Form {...form}>
            <form
              onSubmit={form.handleSubmit(onSubmit)}
              className="grid gap-3"
              noValidate
            >
              <FormField
                control={form.control}
                name="label"
                render={({ field }) => (
                  <FormItem>
                    <FormLabel>Label</FormLabel>
                    <FormControl>
                      <Input {...field} value={field.value ?? ''} />
                    </FormControl>
                    <FormMessage />
                  </FormItem>
                )}
              />

              <FormField
                control={form.control}
                name="description"
                render={({ field }) => (
                  <FormItem>
                    <FormLabel>Description (optional)</FormLabel>
                    <FormControl>
                      <Textarea
                        rows={2}
                        {...field}
                        value={field.value ?? ''}
                      />
                    </FormControl>
                    <FormMessage />
                  </FormItem>
                )}
              />

              <FormField
                control={form.control}
                name="is_required"
                render={({ field }) => (
                  <FormItem className="flex flex-col">
                    <FormLabel
                      htmlFor={`required-${item.id}`}
                      className="mb-2"
                    >
                      Required
                    </FormLabel>
                    <FormControl>
                      <input
                        id={`required-${item.id}`}
                        type="checkbox"
                        className="size-4 accent-foreground"
                        checked={field.value ?? false}
                        onChange={(e) => field.onChange(e.target.checked)}
                      />
                    </FormControl>
                    <FormMessage />
                  </FormItem>
                )}
              />

              <FormField
                control={form.control}
                name="weekdays_mask"
                render={({ field }) => (
                  <FormItem className="flex flex-col">
                    <FormLabel className="mb-2">Días</FormLabel>
                    <FormControl>
                      <WeekdayToggleRow
                        idPrefix={item.id}
                        value={field.value ?? WEEKDAYS_MASK_ALL}
                        onChange={(mask) => field.onChange(mask)}
                        disabled={update.isPending || del.isPending}
                      />
                    </FormControl>
                    <FormMessage />
                  </FormItem>
                )}
              />

              <div className="flex items-center justify-end gap-2">
                <Button
                  type="button"
                  variant="outline"
                  onClick={() => setConfirmOpen(true)}
                  disabled={del.isPending}
                >
                  <Trash2 className="size-4" aria-hidden />
                  <span className="ml-1">Delete</span>
                </Button>
                <Button type="submit" disabled={saveDisabled}>
                  {update.isPending ? 'Saving…' : 'Save'}
                </Button>
              </div>
            </form>
          </Form>
        </div>
      </div>

      <Dialog
        open={confirmOpen}
        onOpenChange={(next) => {
          if (del.isPending) return;
          setConfirmOpen(next);
        }}
      >
        <DialogContent aria-describedby={`delete-item-desc-${item.id}`}>
          <DialogHeader>
            <DialogTitle>Delete item?</DialogTitle>
            <DialogDescription id={`delete-item-desc-${item.id}`}>
              This will permanently remove &ldquo;{item.label}&rdquo; from the
              template. This cannot be undone.
            </DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button
              type="button"
              variant="outline"
              onClick={() => setConfirmOpen(false)}
              disabled={del.isPending}
            >
              Cancel
            </Button>
            <Button
              type="button"
              variant="destructive"
              onClick={onConfirmDelete}
              disabled={del.isPending}
            >
              {del.isPending ? 'Deleting…' : 'Delete'}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}
