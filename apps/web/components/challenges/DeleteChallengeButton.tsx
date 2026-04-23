// DeleteChallengeButton — destructive action at the bottom of the detail page.
//
// Mirrors DeleteTemplateButton (same confirm-dialog pattern — ADR-017 does
// not install shadcn's AlertDialog, so we use Dialog + destructive Button;
// aria-describedby preserves a11y parity).
//
// Flow:
//   1. Click "Delete challenge" → opens a confirm Dialog.
//   2. Confirm → useDeleteChallenge.mutateAsync(id).
//   3. On success → router.push('/challenges'). Hook toasts + invalidates.
//   4. On error (typically 409 when a page_instance references the row in
//      M5+) → hook toasts the server's reason; the dialog closes and the
//      user stays on the detail page so they can see why.
//
// Note: the 409 path is theoretical in M3 — there are no page_instances
// yet. The handler is still wired up so we don't have to revisit Phase 5
// when M5 adds referential integrity.

'use client';

import { useRouter } from 'next/navigation';
import { useState } from 'react';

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
import { useDeleteChallenge } from '@/lib/api/hooks/useChallengeMutations';

type Props = {
  challengeId: string;
  challengeLabel: string;
};

export function DeleteChallengeButton({ challengeId, challengeLabel }: Props) {
  const [open, setOpen] = useState(false);
  const router = useRouter();
  const del = useDeleteChallenge();

  const onConfirm = async () => {
    try {
      await del.mutateAsync(challengeId);
      setOpen(false);
      router.push('/challenges');
    } catch {
      // Hook toasts. Close the dialog so the toast is visible; the user
      // stays on the detail page because the row still exists.
      setOpen(false);
    }
  };

  return (
    <Dialog
      open={open}
      onOpenChange={(next) => {
        if (del.isPending) return;
        setOpen(next);
      }}
    >
      <DialogTrigger asChild>
        <Button variant="destructive">Delete challenge</Button>
      </DialogTrigger>
      <DialogContent aria-describedby="delete-challenge-desc">
        <DialogHeader>
          <DialogTitle>Delete challenge?</DialogTitle>
          <DialogDescription id="delete-challenge-desc">
            &ldquo;{challengeLabel}&rdquo; will be removed. Any linked pages
            will block deletion — you&apos;ll see the reason in a toast.
          </DialogDescription>
        </DialogHeader>
        <DialogFooter>
          <Button
            type="button"
            variant="outline"
            onClick={() => setOpen(false)}
            disabled={del.isPending}
          >
            Cancel
          </Button>
          <Button
            type="button"
            variant="destructive"
            onClick={onConfirm}
            disabled={del.isPending}
          >
            {del.isPending ? 'Deleting…' : 'Delete challenge'}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
