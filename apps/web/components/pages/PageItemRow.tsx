// PageItemRow — one row in the page detail, rendering a single template_item
// with a type-appropriate input backed by per-row RHF (ADR-018).
//
// Per design #339 + tasks #345 (5.2/5.3): each row OWNS its own `useForm()`
// instance, picks the matching Zod schema from `lib/schemas/itemResult.ts`,
// and exposes an explicit Save button — NO autosave, NO debounce, NO mega-
// form wrapping the whole page. This mirrors the M3 TemplateItemRow pattern
// and keeps dirty state isolated per field.
//
// Type → input mapping (ADR-023):
//   - `checkbox` → shadcn Checkbox. Writes `{value_bool: boolean}`.
//   - `text`     → shadcn Input (text). Zod `.min(1)` — empty string is
//                  rejected with "Save deletes the entry" copy because the
//                  API refuses `value_text=""` (Phase 2 deviation #349).
//   - `number`   → shadcn Input (type=number), step=1 default. Writes
//                  `{value_number: number}`.
//
// Defaults are hydrated from the embedded `item_result` if one exists for
// this template_item; otherwise the row starts empty/unchecked.
//
// Save is disabled until `formState.isDirty && formState.isValid` — the
// explicit-save contract from ADR-018 means "only write when the user has
// changed something AND the change passes validation".

'use client';

import { useForm, type Resolver } from 'react-hook-form';
import { zodResolver } from '@hookform/resolvers/zod';

import { Button } from '@/components/ui/button';
import { Checkbox } from '@/components/ui/checkbox';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import {
  itemResultBooleanSchema,
  itemResultNumberSchema,
  itemResultTextSchema,
  type ItemResultBooleanInput,
  type ItemResultNumberInput,
  type ItemResultTextInput,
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

/**
 * Dispatches to the right typed sub-component so each row's `useForm()` can
 * narrow its generic on the correct Zod schema. A single generic wrapper
 * form would force us to fight the type system — three tiny branches are
 * cheaper and clearer.
 */
export function PageItemRow({ pageId, item, result }: Props) {
  if (item.type === 'checkbox') {
    return <BooleanRow pageId={pageId} item={item} result={result} />;
  }
  if (item.type === 'text') {
    return <TextRow pageId={pageId} item={item} result={result} />;
  }
  return <NumberRow pageId={pageId} item={item} result={result} />;
}

function RowShell({
  label,
  description,
  isRequired,
  children,
}: {
  label: string;
  description?: string | null;
  isRequired: boolean;
  children: React.ReactNode;
}) {
  return (
    <div className="flex flex-col gap-2 rounded-lg border p-4">
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <p className="font-medium leading-none">
            {label}
            {isRequired ? (
              <span aria-hidden className="ml-1 text-destructive">
                *
              </span>
            ) : null}
          </p>
          {description ? (
            <p className="mt-1 text-xs text-muted-foreground">{description}</p>
          ) : null}
        </div>
      </div>
      {children}
    </div>
  );
}

// --- boolean / checkbox ----------------------------------------------------

function BooleanRow({ pageId, item, result }: Props) {
  const defaultValue = result?.value_bool ?? false;
  const form = useForm<ItemResultBooleanInput>({
    resolver: zodResolver(itemResultBooleanSchema) as Resolver<ItemResultBooleanInput>,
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
    <RowShell
      label={item.label}
      description={item.description}
      isRequired={item.is_required}
    >
      <form onSubmit={onSubmit} className="flex items-center justify-between gap-3">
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
    </RowShell>
  );
}

// --- text -----------------------------------------------------------------

function TextRow({ pageId, item, result }: Props) {
  const defaultValue = result?.value_text ?? '';
  const form = useForm<ItemResultTextInput>({
    resolver: zodResolver(itemResultTextSchema) as Resolver<ItemResultTextInput>,
    defaultValues: { value_text: defaultValue },
    mode: 'onChange',
  });
  const upsert = useUpsertItemResult(pageId);

  const canSubmit =
    form.formState.isDirty && form.formState.isValid && !upsert.isPending;

  const onSubmit = form.handleSubmit(async (values) => {
    await upsert.mutateAsync({
      templateItemId: item.id,
      body: { value_text: values.value_text },
    });
    form.reset({ value_text: values.value_text });
  });

  const inputId = `item-${item.id}-text`;
  const errorId = `${inputId}-error`;
  const error = form.formState.errors.value_text?.message;

  return (
    <RowShell
      label={item.label}
      description={item.description}
      isRequired={item.is_required}
    >
      <form onSubmit={onSubmit} className="flex flex-col gap-2">
        <div className="flex items-start gap-2">
          <div className="min-w-0 flex-1">
            <Input
              id={inputId}
              type="text"
              aria-label={item.label}
              aria-invalid={!!error}
              aria-describedby={error ? errorId : undefined}
              {...form.register('value_text')}
            />
            {error ? (
              <p id={errorId} className="mt-1 text-xs text-destructive">
                {error}
              </p>
            ) : null}
          </div>
          <Button type="submit" size="sm" disabled={!canSubmit}>
            {upsert.isPending ? 'Saving…' : 'Save'}
          </Button>
        </div>
      </form>
    </RowShell>
  );
}

// --- number ---------------------------------------------------------------

function NumberRow({ pageId, item, result }: Props) {
  // `value_number` comes back as string from the API (Decimal). Coerce to
  // number for the form; if parsing fails we start empty (NaN guarded by
  // Zod's `.finite()`).
  // Parse saved value → finite number. If parsing fails (e.g. the server
  // stored "NaN" somehow) we fall back to 0; the user will still have to
  // edit the field to save (isDirty gate), so the 0 default is harmless.
  const parsed = result?.value_number != null ? Number(result.value_number) : NaN;
  const initial = Number.isFinite(parsed) ? parsed : 0;
  const form = useForm<ItemResultNumberInput>({
    resolver: zodResolver(itemResultNumberSchema) as Resolver<ItemResultNumberInput>,
    defaultValues: { value_number: initial },
    mode: 'onChange',
  });
  const upsert = useUpsertItemResult(pageId);

  const canSubmit =
    form.formState.isDirty && form.formState.isValid && !upsert.isPending;

  const onSubmit = form.handleSubmit(async (values) => {
    await upsert.mutateAsync({
      templateItemId: item.id,
      body: { value_number: String(values.value_number) },
    });
    form.reset({ value_number: values.value_number });
  });

  const inputId = `item-${item.id}-num`;
  const errorId = `${inputId}-error`;
  const error = form.formState.errors.value_number?.message;

  return (
    <RowShell
      label={item.label}
      description={item.description}
      isRequired={item.is_required}
    >
      <form onSubmit={onSubmit} className="flex flex-col gap-2">
        <div className="flex items-start gap-2">
          <div className="min-w-0 flex-1">
            <Input
              id={inputId}
              type="number"
              step="any"
              aria-label={item.label}
              aria-invalid={!!error}
              aria-describedby={error ? errorId : undefined}
              {...form.register('value_number', { valueAsNumber: true })}
            />
            {error ? (
              <p id={errorId} className="mt-1 text-xs text-destructive">
                {error}
              </p>
            ) : null}
          </div>
          <Button type="submit" size="sm" disabled={!canSubmit}>
            {upsert.isPending ? 'Saving…' : 'Save'}
          </Button>
        </div>
      </form>
    </RowShell>
  );
}
