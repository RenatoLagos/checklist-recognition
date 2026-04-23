// DeleteTemplateButton — destructive action at the bottom of the detail page.
//
// Flow:
//   1. Click "Delete template" → opens a confirm Dialog.
//      (ADR-017 doesn't install shadcn's AlertDialog, so we use Dialog plus
//       a destructive Button. Accessibility parity is maintained via the
//       aria-describedby hook on DialogContent.)
//   2. Confirm → useDeleteTemplate.mutateAsync(id).
//   3. On success (hook toasts + invalidates) → router.push('/habits').
//   4. On error → hook toasts; dialog stays open so the user can retry.
//
// The template is soft-deleted server-side; the list won't show it again,
// and detail GET still works if the user navigates back by URL. We take
// the user to the list rather than refetching on a dead detail page.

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
import { useDeleteTemplate } from '@/lib/api/hooks/useTemplateMutations';

type Props = {
  templateId: string;
  templateLabel: string;
};

export function DeleteTemplateButton({ templateId, templateLabel }: Props) {
  const [open, setOpen] = useState(false);
  const router = useRouter();
  const del = useDeleteTemplate();

  const onConfirm = async () => {
    try {
      await del.mutateAsync(templateId);
      setOpen(false);
      router.push('/habits');
    } catch {
      // Hook toasts.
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
        <Button variant="destructive">Delete template</Button>
      </DialogTrigger>
      <DialogContent aria-describedby="delete-template-desc">
        <DialogHeader>
          <DialogTitle>Delete template?</DialogTitle>
          <DialogDescription id="delete-template-desc">
            &ldquo;{templateLabel}&rdquo; will be removed from your list. Any
            printed pages that already reference it stay linked for historical
            records.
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
            {del.isPending ? 'Deleting…' : 'Delete template'}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
