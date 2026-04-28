// AutoGeneratePagesDialog — bulk-create the next N pages on a challenge
// (post-M10 follow-up).
//
// The dialog asks ONE question: how many days to generate. The next
// day to generate is auto-detected from the parent's `unusedDays`
// (the same prop CreatePageDialog already receives) — there's no need
// to ask the user for it. The submit button POSTs to
// `/challenges/{id}/pages/auto-generate`; on success the toast +
// invalidation flow lives in `useAutoGeneratePages`.
//
// UX notes:
//   - Default `count` is `min(unusedDays.length, 120)` so a user with
//     5 days left and a 120-cap pre-fills with 5 (the natural intent).
//     A challenge already at total_days surfaces a disabled trigger.
//   - The helper text "Next day to generate: Day X" mirrors the
//     server's first-gap walk so the user can audit what's about to
//     happen before clicking Generate.
//   - Errors fall through to the hook's toast — keeping the dialog
//     open lets the user retry without losing context.

'use client';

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
import { useAutoGeneratePages } from '@/lib/api/hooks/usePageMutations';

const MIN_COUNT = 1;
const MAX_COUNT = 120;

type Props = {
  challengeId: string;
  /**
   * Days 1..total_days that have NOT been instantiated yet. Sorted
   * ASC. The dialog reads `unusedDays[0]` as the auto-detected
   * "next day" and uses `unusedDays.length` to pre-seed the count.
   */
  unusedDays: number[];
  /** When true, the trigger is disabled (no available days, or total_days==0). */
  disabled?: boolean;
  /** Tooltip text on the disabled trigger. */
  disabledReason?: string;
  /** Custom trigger. Defaults to a secondary "Auto generate" button. */
  trigger?: React.ReactNode;
};

type FormValues = { count: number };

export function AutoGeneratePagesDialog({
  challengeId,
  unusedDays,
  disabled,
  disabledReason,
  trigger,
}: Props) {
  const [open, setOpen] = useState(false);
  const autoGenerate = useAutoGeneratePages(challengeId);

  // Default count: fill all remaining days, capped at MAX_COUNT.
  const defaultCount = Math.max(
    MIN_COUNT,
    Math.min(unusedDays.length || MIN_COUNT, MAX_COUNT),
  );
  const nextDay = unusedDays[0];

  const form = useForm<FormValues>({
    defaultValues: { count: defaultCount },
  });

  // Reseed `count` whenever the dialog opens — the parent's unusedDays
  // may have shrunk between two opens (e.g. another mutation completed)
  // and we want the field to reflect the freshest "fill remaining" intent.
  useEffect(() => {
    if (!open) return;
    form.setValue('count', defaultCount, { shouldValidate: false });
  }, [open, defaultCount, form]);

  const onSubmit: SubmitHandler<FormValues> = async (values) => {
    // Belt-and-braces clamp — RHF + native min/max already constrain,
    // but a hand-typed value or a paste could slip through. Server
    // also validates 1..120 so this is mostly UX defense.
    const clamped = Math.max(
      MIN_COUNT,
      Math.min(MAX_COUNT, Math.floor(Number(values.count) || 0)),
    );
    try {
      await autoGenerate.mutateAsync({ count: clamped });
      setOpen(false);
      form.reset({ count: defaultCount });
    } catch {
      // Hook has already toasted via normalizeApiError. Keep the
      // dialog open so the user can adjust and retry.
    }
  };

  const handleOpenChange = (next: boolean) => {
    if (autoGenerate.isPending) return;
    if (!next) form.reset({ count: defaultCount });
    setOpen(next);
  };

  const defaultTrigger = (
    <Button
      variant="secondary"
      disabled={disabled}
      title={disabled ? disabledReason : undefined}
    >
      Auto generate
    </Button>
  );

  return (
    <Dialog open={open} onOpenChange={handleOpenChange}>
      <DialogTrigger asChild>{trigger ?? defaultTrigger}</DialogTrigger>
      <DialogContent aria-describedby="auto-generate-pages-desc">
        <DialogHeader>
          <DialogTitle>Auto generate pages</DialogTitle>
          <DialogDescription id="auto-generate-pages-desc">
            Bulk-create the next missing days for this challenge. Existing
            days are skipped silently.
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
              name="count"
              rules={{
                required: 'Required',
                min: { value: MIN_COUNT, message: `Min ${MIN_COUNT}` },
                max: { value: MAX_COUNT, message: `Max ${MAX_COUNT}` },
              }}
              render={({ field }) => (
                <FormItem>
                  <FormLabel>How many days?</FormLabel>
                  <FormControl>
                    <Input
                      type="number"
                      min={MIN_COUNT}
                      max={MAX_COUNT}
                      step={1}
                      inputMode="numeric"
                      aria-label="How many days?"
                      {...field}
                      onChange={(e) =>
                        field.onChange(Number(e.target.value))
                      }
                    />
                  </FormControl>
                  <p
                    className="text-sm text-muted-foreground"
                    data-testid="auto-generate-next-day"
                  >
                    {nextDay !== undefined
                      ? `Next day to generate: Day ${nextDay}`
                      : 'No remaining days — challenge is already full.'}
                  </p>
                  <FormMessage />
                </FormItem>
              )}
            />

            <DialogFooter>
              <Button
                type="button"
                variant="outline"
                onClick={() => handleOpenChange(false)}
                disabled={autoGenerate.isPending}
              >
                Cancel
              </Button>
              <Button
                type="submit"
                disabled={autoGenerate.isPending || unusedDays.length === 0}
              >
                {autoGenerate.isPending ? 'Generating…' : 'Generate'}
              </Button>
            </DialogFooter>
          </form>
        </Form>
      </DialogContent>
    </Dialog>
  );
}
