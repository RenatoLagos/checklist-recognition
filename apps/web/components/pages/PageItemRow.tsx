// PageItemRow — one row in the page detail, rendering a single template_item
// as a checkbox backed by per-row RHF (ADR-018).
//
// Per design #339 + tasks #345 (5.2/5.3): each row OWNS its own `useForm()`
// instance and exposes an explicit Save button — NO autosave, NO debounce,
// NO mega-form wrapping the whole page. This mirrors the M3 TemplateItemRow
// pattern and keeps dirty state isolated per item.
//
// Checkbox-only invariant (ADR-039 — promoted to v1 product invariant via
// migration 0006). Template items no longer carry a `type`; every row is a
// checkbox writing `{value_bool: boolean}`. The polymorphic legs (text /
// number) were removed from the DB and the API surface — there is no
// type dispatch anymore.
//
// Save is disabled until `formState.isDirty && formState.isValid` — the
// explicit-save contract from ADR-018 means "only write when the user has
// changed something AND the change passes validation".

'use client';

import { useForm, type Resolver } from 'react-hook-form';
import { zodResolver } from '@hookform/resolvers/zod';

import { Button } from '@/components/ui/button';
import { Checkbox } from '@/components/ui/checkbox';
import { Label } from '@/components/ui/label';
import {
  itemResultSchema,
  type ItemResultInput,
} from '@/lib/schemas/itemResult';
import { useUpsertItemResult } from '@/lib/api/hooks/useItemResults';
import type { components } from '@/lib/api/schema';

type TemplateItemRead = components['schemas']['TemplateItemRead'];
type ItemResultRead = components['schemas']['ItemResultRead'];

type Props = {
  pageId: string;
  item: TemplateItemRead;
  /** Current saved result for this template_item, if any. */
  result?: ItemResultRead;
};

export function PageItemRow({ pageId, item, result }: Props) {
  const defaultValue = result?.value_bool ?? false;
  const form = useForm<ItemResultInput>({
    resolver: zodResolver(itemResultSchema) as Resolver<ItemResultInput>,
    defaultValues: { value_bool: defaultValue },
    mode: 'onChange',
  });
  const upsert = useUpsertItemResult(pageId);

  const value = form.watch('value_bool');
  const canSubmit =
    form.formState.isDirty && form.formState.isValid && !upsert.isPending;

  const onSubmit = form.handleSubmit(async (values) => {
    await upsert.mutateAsync({
      templateItemId: item.id,
      body: { value_bool: values.value_bool },
    });
    form.reset({ value_bool: values.value_bool });
  });

  const checkboxId = `item-${item.id}-bool`;

  return (
    <div className="flex flex-col gap-2 rounded-lg border p-4">
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <p className="font-medium leading-none">
            {item.label}
            {item.is_required ? (
              <span aria-hidden className="ml-1 text-destructive">
                *
              </span>
            ) : null}
          </p>
          {item.description ? (
            <p className="mt-1 text-xs text-muted-foreground">
              {item.description}
            </p>
          ) : null}
        </div>
      </div>
      <form
        onSubmit={onSubmit}
        className="flex items-center justify-between gap-3"
      >
        <div className="flex items-center gap-2">
          <Checkbox
            id={checkboxId}
            checked={value}
            onCheckedChange={(next) => {
              // Radix emits 'indeterminate' for tri-state; our schema only
              // allows boolean, so coerce defensively.
              form.setValue('value_bool', next === true, {
                shouldDirty: true,
                shouldValidate: true,
              });
            }}
            aria-label={item.label}
          />
          <Label htmlFor={checkboxId} className="cursor-pointer">
            {value ? 'Completed' : 'Not completed'}
          </Label>
        </div>
        <Button type="submit" size="sm" disabled={!canSubmit}>
          {upsert.isPending ? 'Saving…' : 'Save'}
        </Button>
      </form>
    </div>
  );
}
