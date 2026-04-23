// DeletePageButton — destructive action at the bottom of the page detail.
//
// Mirrors DeleteChallengeButton / DeleteTemplateButton (same confirm-dialog
// pattern — ADR-017 does NOT install shadcn's AlertDialog, so we use Dialog +
// destructive Button; aria-describedby preserves a11y parity).
//
// Flow:
//   1. Click "Delete page" → opens a confirm Dialog.
//   2. Dialog body calls out the CASCADE: "This will delete the page and N
//      manual entries." N comes from `item_results.length` on the page.
//   3. Confirm → useDeletePage.mutateAsync(). Hook toasts + invalidates the
//      three keys (pages list + challenge detail + challenges master list).
//   4. On success → router.push(`/challenges/${challengeId}/pages`).
//   5. On error (typically 404 if the page was deleted in another tab) → hook
//      toasts; we close the dialog and let the user see the toast.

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
import { useDeletePage } from '@/lib/api/hooks/usePageMutations';

type Props = {
  pageId: string;
  challengeId: string;
  /** Human-readable label for the confirm dialog (usually `display_date`). */
  pageLabel: string;
  /** Count of `item_results` on the page; drives the CASCADE warning text. */
  itemResultCount: number;
};

export function DeletePageButton({
  pageId,
  challengeId,
  pageLabel,
  itemResultCount,
}: Props) {
  const [open, setOpen] = useState(false);
  const router = useRouter();
  const del = useDeletePage(pageId, challengeId);

  const onConfirm = async () => {
    try {
      await del.mutateAsync();
      setOpen(false);
      router.push(`/challenges/${challengeId}/pages`);
    } catch {
      // Hook toasts. Close so the toast is visible; stay on the page because
      // the row may still exist (e.g. 500).
      setOpen(false);
    }
  };

  const entries =
    itemResultCount === 1 ? '1 manual entry' : `${itemResultCount} manual entries`;

  return (
    <Dialog
      open={open}
      onOpenChange={(next) => {
        if (del.isPending) return;
        setOpen(next);
      }}
    >
      <DialogTrigger asChild>
        <Button variant="destructive" aria-label="Delete page">
          Delete page
        </Button>
      </DialogTrigger>
      <DialogContent aria-describedby="delete-page-desc">
        <DialogHeader>
          <DialogTitle>Delete page?</DialogTitle>
          <DialogDescription id="delete-page-desc">
            &ldquo;{pageLabel}&rdquo; will be removed. This will delete the page
            and {entries}. This action cannot be undone.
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
            {del.isPending ? 'Deleting…' : 'Delete page'}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
