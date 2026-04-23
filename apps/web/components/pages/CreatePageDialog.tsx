// CreatePageDialog — the "Add page" flow on /challenges/[id]/pages
// (M4 Phase 4, tasks 4.3 + 4.4).
//
// Flow:
//   1. User clicks trigger — Dialog opens with an empty RHF form.
//   2. Form fields:
//        - challenge_day  →  Select of unused days (1..total_days minus the
//                            days already instantiated; computed by parent
//                            page and passed via `unusedDays`).
//        - template_id    →  Select of templates (`useTemplates()`). If only
//                            one template exists, preselected. Phase 2
//                            deviation #349 — no challenge-level default.
//        - iso_date       →  <Input type="date"> — defaults to today.
//        - display_date   →  Input; auto-populated from iso_date on change
//                            with a human-readable formatter. User can edit.
//   3. On valid submit: useCreatePage.mutateAsync → toast + close + reset.
//      We DO NOT router.push to the Phase 5 detail route (which 404s in M4).
//      Instead we stay on the list; the mutation invalidates pages.list so
//      the new card appears in the grid.
//
// Phase 3 carry-forward risks we keep in mind:
//   - `template_id` is REQUIRED by the server — surfaced as a field, no
//     hidden default (risk #1 from phase-3-apply).
//   - `display_date` is REQUIRED (1..128 chars) — we seed from iso_date via
//     a local formatter but allow the user to override (risk #2).
//   - The hook surfaces server 422 / 409 verbatim through sonner — we do NOT
//     swallow them (risk #3: detail-level DELETE is Phase 5).
//
// No `.default()` on Zod fields (Zod v4 + RHF resolver gotcha — ADR-018 note):
// defaults live in RHF `defaultValues`, not the schema.

'use client';

import { zodResolver } from '@hookform/resolvers/zod';
import { useEffect, useState } from 'react';
import { useForm, type SubmitHandler } from 'react-hook-form';

import { Button } from '@/components/ui/button';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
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
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select';
import { useCreatePage } from '@/lib/api/hooks/usePageMutations';
import { useTemplates } from '@/lib/api/hooks/useTemplates';
import {
  pageCreateSchema,
  type PageCreateInput,
} from '@/lib/schemas/page';

type Props = {
  challengeId: string;
  /** Days 1..total_days that have NOT been instantiated yet. Sorted ASC. */
  unusedDays: number[];
  /** When true, the trigger is disabled (no available days, or total_days==0). */
  disabled?: boolean;
  /** Tooltip/aria-label on the disabled trigger. */
  disabledReason?: string;
  /** Custom trigger. Defaults to a primary "Add page" button. */
  trigger?: React.ReactNode;
};

function todayIso(): string {
  const d = new Date();
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, '0');
  const day = String(d.getDate()).padStart(2, '0');
  return `${y}-${m}-${day}`;
}

// Turn 'YYYY-MM-DD' into a readable label like 'Apr 23, 2026'. Locale is the
// browser's; for v1 we accept locale drift — the user can override the field.
function formatDisplayDate(iso: string): string {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(iso)) return '';
  // Construct a LOCAL Date from the ISO parts to avoid timezone off-by-one
  // (new Date('2026-04-23') would parse as UTC midnight and shift locally).
  const [y, m, d] = iso.split('-').map((n) => Number.parseInt(n, 10));
  const dt = new Date(y, m - 1, d);
  return dt.toLocaleDateString(undefined, {
    year: 'numeric',
    month: 'short',
    day: 'numeric',
  });
}

export function CreatePageDialog({
  challengeId,
  unusedDays,
  disabled,
  disabledReason,
  trigger,
}: Props) {
  const [open, setOpen] = useState(false);
  const createPage = useCreatePage(challengeId);
  const templatesQuery = useTemplates();

  const form = useForm<PageCreateInput>({
    resolver: zodResolver(pageCreateSchema),
    defaultValues: {
      template_id: '',
      challenge_day: unusedDays[0] ?? 1,
      iso_date: todayIso(),
      display_date: formatDisplayDate(todayIso()),
    },
  });

  // Preselect the only template if exactly one exists. Re-runs when the
  // templates list resolves AFTER the dialog opens (rare but possible).
  useEffect(() => {
    if (!open) return;
    const list = templatesQuery.data;
    if (!list || list.length === 0) return;
    const current = form.getValues('template_id');
    if (current.length === 0 && list.length === 1) {
      form.setValue('template_id', list[0].id, { shouldValidate: false });
    }
  }, [open, templatesQuery.data, form]);

  // When the Dialog opens, reseed `challenge_day` with the first unused day
  // so the Select is not stale after a prior mutation shrinks `unusedDays`.
  useEffect(() => {
    if (!open) return;
    if (unusedDays.length === 0) return;
    const current = form.getValues('challenge_day');
    if (!unusedDays.includes(current)) {
      form.setValue('challenge_day', unusedDays[0], { shouldValidate: false });
    }
  }, [open, unusedDays, form]);

  const onSubmit: SubmitHandler<PageCreateInput> = async (values) => {
    try {
      await createPage.mutateAsync(values);
      form.reset({
        template_id: '',
        challenge_day: unusedDays[0] ?? 1,
        iso_date: todayIso(),
        display_date: formatDisplayDate(todayIso()),
      });
      setOpen(false);
      // Intentional: do NOT router.push to `/challenges/[id]/pages/[pageId]`
      // in M4 — that detail route is Phase 5. Staying on the list keeps the
      // user oriented and the new PageCard pops in via cache invalidation.
    } catch {
      // Hook already toasted via normalizeApiError (422 / 409 both surface
      // verbatim). Keep the dialog open so the user can tweak inputs.
    }
  };

  const handleOpenChange = (next: boolean) => {
    if (createPage.isPending) return;
    if (!next) form.reset();
    setOpen(next);
  };

  const defaultTrigger = (
    <Button disabled={disabled} title={disabled ? disabledReason : undefined}>
      Add page
    </Button>
  );

  return (
    <Dialog open={open} onOpenChange={handleOpenChange}>
      <DialogTrigger asChild>{trigger ?? defaultTrigger}</DialogTrigger>
      <DialogContent aria-describedby="create-page-desc">
        <DialogHeader>
          <DialogTitle>Add page</DialogTitle>
          <DialogDescription id="create-page-desc">
            Pick a day, a template, and a date. You can fill in the entries
            afterwards.
          </DialogDescription>
        </DialogHeader>

        <Form {...form}>
          <form
            onSubmit={form.handleSubmit(onSubmit)}
            className="grid gap-4"
            noValidate
          >
            <FormField
              control={form.control}
              name="challenge_day"
              render={({ field }) => (
                <FormItem>
                  <FormLabel>Day</FormLabel>
                  <Select
                    value={String(field.value)}
                    onValueChange={(v) => field.onChange(Number(v))}
                    disabled={unusedDays.length === 0}
                  >
                    <FormControl>
                      <SelectTrigger className="w-full">
                        <SelectValue placeholder="Pick a day" />
                      </SelectTrigger>
                    </FormControl>
                    <SelectContent>
                      {unusedDays.map((day) => (
                        <SelectItem key={day} value={String(day)}>
                          Day {day}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                  <FormMessage />
                </FormItem>
              )}
            />

            <FormField
              control={form.control}
              name="template_id"
              render={({ field }) => (
                <FormItem>
                  <FormLabel>Template</FormLabel>
                  <Select
                    value={field.value}
                    onValueChange={field.onChange}
                    disabled={
                      templatesQuery.isPending ||
                      (templatesQuery.data?.length ?? 0) === 0
                    }
                  >
                    <FormControl>
                      <SelectTrigger className="w-full">
                        <SelectValue
                          placeholder={
                            templatesQuery.isPending
                              ? 'Loading templates…'
                              : (templatesQuery.data?.length ?? 0) === 0
                                ? 'No templates available'
                                : 'Pick a template'
                          }
                        />
                      </SelectTrigger>
                    </FormControl>
                    <SelectContent>
                      {(templatesQuery.data ?? []).map((t) => (
                        <SelectItem key={t.id} value={t.id}>
                          {t.title}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                  <FormMessage />
                </FormItem>
              )}
            />

            <div className="grid grid-cols-2 gap-4">
              <FormField
                control={form.control}
                name="iso_date"
                render={({ field }) => (
                  <FormItem>
                    <FormLabel>Date</FormLabel>
                    <FormControl>
                      <Input
                        type="date"
                        {...field}
                        onChange={(e) => {
                          const iso = e.target.value;
                          field.onChange(iso);
                          // Auto-populate display_date as the user picks a
                          // date. Only overwrite when the display field was
                          // EMPTY or matched the previous iso's formatting —
                          // respects manual edits.
                          const currentDisplay =
                            form.getValues('display_date');
                          const prevAutoFromIso = formatDisplayDate(
                            form.getValues('iso_date'),
                          );
                          if (
                            currentDisplay.length === 0 ||
                            currentDisplay === prevAutoFromIso
                          ) {
                            form.setValue(
                              'display_date',
                              formatDisplayDate(iso),
                              { shouldValidate: false },
                            );
                          }
                        }}
                      />
                    </FormControl>
                    <FormMessage />
                  </FormItem>
                )}
              />

              <FormField
                control={form.control}
                name="display_date"
                render={({ field }) => (
                  <FormItem>
                    <FormLabel>Display date</FormLabel>
                    <FormControl>
                      <Input placeholder="Apr 23, 2026" {...field} />
                    </FormControl>
                    <FormMessage />
                  </FormItem>
                )}
              />
            </div>

            <DialogFooter>
              <Button
                type="button"
                variant="outline"
                onClick={() => handleOpenChange(false)}
                disabled={createPage.isPending}
              >
                Cancel
              </Button>
              <Button
                type="submit"
                disabled={createPage.isPending || unusedDays.length === 0}
              >
                {createPage.isPending ? 'Creating…' : 'Create'}
              </Button>
            </DialogFooter>
          </form>
        </Form>
      </DialogContent>
    </Dialog>
  );
}
