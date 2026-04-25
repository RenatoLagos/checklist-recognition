// ChallengeMetadataForm — edits the top-level fields of a challenge
// (name, description, total_days, start_date, end_date) via PATCH.
//
// ADR-018 contract:
//   - ONE RHF form with ONE explicit Save button. No autosave, no per-field
//     commits. The Save button is disabled until the form is dirty AND valid.
//   - Status is INTENTIONALLY ABSENT from this form — FSM transitions are
//     surfaced as dedicated buttons (StatusTransitionButtons) so the valid
//     moves are explicit in the UX instead of hiding in a select.
//
// Flow:
//   - defaultValues built from the challenge prop. The server normalizes
//     nullable fields (description, end_date) to `null`, so we coerce
//     `null` → '' for text / date inputs. On submit we reverse the coercion
//     so empty strings clear the column.
//   - mutation.mutateAsync → toast + invalidation happens inside the hook.
//   - On success we call form.reset(values) so `isDirty` flips back to
//     false and Save re-disables until the user edits again.

'use client';

import { zodResolver } from '@hookform/resolvers/zod';
import { useEffect } from 'react';
import { useForm, type SubmitHandler } from 'react-hook-form';

import { Button } from '@/components/ui/button';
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
import type { ChallengeRead } from '@/lib/api/hooks/useChallenge';
import { useUpdateChallenge } from '@/lib/api/hooks/useChallengeMutations';
import type { components } from '@/lib/api/schema';
import {
  challengeUpdateSchema,
  computeInclusiveEndDate,
  type ChallengeUpdateInput,
} from '@/lib/schemas/challenge';

type ChallengeUpdateBody = components['schemas']['ChallengeUpdate'];

type Props = {
  challenge: ChallengeRead;
};

export function ChallengeMetadataForm({ challenge }: Props) {
  const update = useUpdateChallenge(challenge.id);

  const form = useForm<ChallengeUpdateInput>({
    resolver: zodResolver(challengeUpdateSchema),
    defaultValues: {
      name: challenge.name,
      description: challenge.description ?? '',
      total_days: challenge.total_days,
      start_date: challenge.start_date,
      end_date: challenge.end_date ?? '',
    },
  });

  // Auto-derive end_date when the user changes start_date or total_days.
  // Mirrors CreateChallengeDialog so the edit flow has the same comfort.
  // We do NOT compute on mount (server-stored end_date may intentionally
  // differ from start + total - 1, e.g. early termination plans). Only
  // user-driven changes (type === 'change') trigger the recompute, so
  // mounting the form with stale-but-valid data won't dirty it.
  useEffect(() => {
    const subscription = form.watch((values, { name, type }) => {
      if (type !== 'change') return;
      if (name !== 'start_date' && name !== 'total_days') return;
      const computed = computeInclusiveEndDate(
        values.start_date,
        values.total_days,
      );
      if (computed === null) return;
      form.setValue('end_date', computed, {
        shouldDirty: true,
        shouldValidate: false,
      });
    });
    return () => subscription.unsubscribe();
  }, [form]);

  const onSubmit: SubmitHandler<ChallengeUpdateInput> = async (values) => {
    // Collapse optional blanks to null so the server clears columns instead
    // of persisting literal empty strings (StrictModel forbids empty-string
    // dates). Required fields (name, total_days, start_date) are always
    // present after Zod validation.
    const body: ChallengeUpdateBody = {
      name: values.name,
      description:
        values.description && values.description.length > 0
          ? values.description
          : null,
      total_days: values.total_days,
      start_date: values.start_date,
      end_date:
        values.end_date && values.end_date.length > 0
          ? values.end_date
          : null,
    };
    try {
      await update.mutateAsync(body);
      // Reset with submitted values so isDirty returns to false and Save
      // re-disables. Coerce nulls back to '' for consistency with defaults.
      form.reset({
        name: values.name,
        description: values.description ?? '',
        total_days: values.total_days,
        start_date: values.start_date,
        end_date: values.end_date ?? '',
      });
    } catch {
      // Hook toasts; keep the form populated so the user can adjust.
    }
  };

  const disabled =
    !form.formState.isDirty || update.isPending || form.formState.isSubmitting;

  return (
    <Form {...form}>
      <form
        onSubmit={form.handleSubmit(onSubmit)}
        className="grid gap-4"
        noValidate
      >
        <FormField
          control={form.control}
          name="name"
          render={({ field }) => (
            <FormItem>
              <FormLabel>Name</FormLabel>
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
                  rows={3}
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
          name="total_days"
          render={({ field }) => (
            <FormItem>
              <FormLabel>Total days</FormLabel>
              <FormControl>
                <Input
                  type="number"
                  min={1}
                  step={1}
                  {...field}
                  value={field.value ?? ''}
                  // valueAsNumber — Zod expects a number; without this RHF
                  // would store "30" as a string and `.int()` would fail.
                  onChange={(e) => field.onChange(e.target.valueAsNumber)}
                />
              </FormControl>
              <FormMessage />
            </FormItem>
          )}
        />

        <div className="grid grid-cols-2 gap-4">
          <FormField
            control={form.control}
            name="start_date"
            render={({ field }) => (
              <FormItem>
                <FormLabel>Start date</FormLabel>
                <FormControl>
                  <Input type="date" {...field} value={field.value ?? ''} />
                </FormControl>
                <FormMessage />
              </FormItem>
            )}
          />

          <FormField
            control={form.control}
            name="end_date"
            render={({ field }) => (
              <FormItem>
                <FormLabel>End date (optional)</FormLabel>
                <FormControl>
                  <Input type="date" {...field} value={field.value ?? ''} />
                </FormControl>
                <FormMessage />
              </FormItem>
            )}
          />
        </div>

        <div className="flex items-center justify-end gap-2">
          <Button type="submit" disabled={disabled}>
            {update.isPending ? 'Saving…' : 'Save'}
          </Button>
        </div>
      </form>
    </Form>
  );
}
