// CreateChallengeDialog — the "New challenge" flow on /challenges.
//
// Flow:
//   1. User clicks the trigger button — dialog opens with an empty RHF form.
//   2. Zod validates client-side (challengeCreateSchema). In particular the
//      `end_date >= start_date` refine fires before we ever hit the network,
//      so the user sees the inline error instantly. The server mirrors this
//      rule for defense-in-depth.
//   3. On valid submit: mutation POSTs to /api/v1/challenges.
//      - onSuccess: hook toasts "Challenge created" and invalidates the list.
//        Dialog closes, router.push sends the user to /challenges/[id]
//        (detail route is Phase 5 — expected to 404 for now).
//      - onError: hook already toasts; dialog stays open so the user can fix
//        input and retry.
//
// Form surface (ADR-018 — explicit Save):
//   - name (Input, required)
//   - description (Textarea, optional)
//   - total_days (Input type=number, valueAsNumber so RHF gets a number not
//     a string — crucial because the Zod schema does `.int()` and would
//     reject "30" as a string)
//   - start_date (Input type=date, required — native date picker)
//   - end_date (Input type=date, optional)
//   - status is INTENTIONALLY NOT in the form. Every new challenge is
//     created 'active'; transitions are a Phase 5 concern via dedicated
//     StatusTransitionButtons (keeps the FSM explicit instead of buried in
//     a select).
//
// Dialog owns its own open state for the same reason as CreateTemplateDialog:
// callers shouldn't need to wire boilerplate. A controlled variant can be
// added later if a programmatic use-case shows up.

'use client';

import { zodResolver } from '@hookform/resolvers/zod';
import { useRouter } from 'next/navigation';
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
import { Textarea } from '@/components/ui/textarea';
import { useCreateChallenge } from '@/lib/api/hooks/useChallengeMutations';
import {
  challengeCreateSchema,
  computeInclusiveEndDate,
  type ChallengeCreateInput,
} from '@/lib/schemas/challenge';

type Props = {
  /** Custom trigger. If omitted, renders a default primary button. */
  trigger?: React.ReactNode;
};

// Today as YYYY-MM-DD in the user's local timezone. Used as the initial
// `start_date` so the date input isn't empty on open. Not the server's
// timezone — v1 treats these as naive dates.
function todayIso(): string {
  const d = new Date();
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, '0');
  const day = String(d.getDate()).padStart(2, '0');
  return `${y}-${m}-${day}`;
}

const DEFAULT_TOTAL_DAYS = 30;

export function CreateChallengeDialog({ trigger }: Props) {
  const [open, setOpen] = useState(false);
  const router = useRouter();
  const createChallenge = useCreateChallenge();

  const initialStart = todayIso();
  const initialEnd =
    computeInclusiveEndDate(initialStart, DEFAULT_TOTAL_DAYS) ?? '';

  const form = useForm<ChallengeCreateInput>({
    resolver: zodResolver(challengeCreateSchema),
    defaultValues: {
      name: '',
      description: '',
      total_days: DEFAULT_TOTAL_DAYS,
      start_date: initialStart,
      // Pre-filled so the dialog feels populated on open: today + 29 days
      // (inclusive 30-day window). User can override; subsequent edits to
      // start_date or total_days re-derive this field via the watch
      // subscription below.
      end_date: initialEnd,
      // Server default is 'active'; we omit status from the payload on submit.
      status: 'active',
    },
  });

  // Auto-derive end_date when the user changes start_date or total_days.
  // This is "set once, follow forever" — every time those source fields
  // change, end_date snaps to start_date + (total_days - 1) days INCLUSIVE.
  // If the user manually overrides end_date, that override survives until
  // the next change to one of the inputs (predictable, single-direction).
  // We listen via form.watch's subscription form so we ONLY react to user
  // changes (type === 'change') — programmatic setValue calls don't loop.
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

  const onSubmit: SubmitHandler<ChallengeCreateInput> = async (values) => {
    // Collapse optional blanks: Zod allows `description: ''` / `end_date: ''`
    // because of the regex allowance on optional fields, but the server
    // expects omitted keys (StrictModel forbids empty-string dates).
    const payload = {
      name: values.name,
      description: values.description?.length ? values.description : null,
      total_days: values.total_days,
      start_date: values.start_date,
      end_date: values.end_date?.length ? values.end_date : null,
      status: 'active' as const,
    };
    try {
      const created = await createChallenge.mutateAsync(payload);
      form.reset();
      setOpen(false);
      router.push(`/challenges/${created.id}`);
    } catch {
      // Hook already toasted via normalizeApiError; keep dialog open for retry.
    }
  };

  const handleOpenChange = (next: boolean) => {
    if (createChallenge.isPending) return;
    if (!next) form.reset();
    setOpen(next);
  };

  return (
    <Dialog open={open} onOpenChange={handleOpenChange}>
      <DialogTrigger asChild>
        {trigger ?? <Button>New challenge</Button>}
      </DialogTrigger>
      <DialogContent aria-describedby="create-challenge-desc">
        <DialogHeader>
          <DialogTitle>New challenge</DialogTitle>
          <DialogDescription id="create-challenge-desc">
            Start a new challenge. You can complete or abandon it later from
            the detail page.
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
              name="name"
              render={({ field }) => (
                <FormItem>
                  <FormLabel>Name</FormLabel>
                  <FormControl>
                    <Input placeholder="Agua 30 días" {...field} />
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
                      placeholder="What is this challenge about?"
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
                      // valueAsNumber — Zod expects a number; without this
                      // RHF would store "30" as a string and `.int()` fails.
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
                      <Input type="date" {...field} />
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
                      <Input
                        type="date"
                        {...field}
                        value={field.value ?? ''}
                      />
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
                disabled={createChallenge.isPending}
              >
                Cancel
              </Button>
              <Button type="submit" disabled={createChallenge.isPending}>
                {createChallenge.isPending ? 'Creating…' : 'Create'}
              </Button>
            </DialogFooter>
          </form>
        </Form>
      </DialogContent>
    </Dialog>
  );
}
