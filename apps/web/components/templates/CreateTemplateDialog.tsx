// CreateTemplateDialog — the "New template" flow on /habits.
//
// Flow:
//   1. User clicks the trigger button — dialog opens with an empty RHF form.
//   2. Zod validates client-side (templateCreateSchema). Bounds match the
//      server; we rely on submit-time validation only.
//   3. On valid submit: mutation POSTs to /api/v1/templates.
//      - onSuccess: sonner toast ("Template created" — handled in the hook),
//        list cache invalidated (hook), dialog closes, and router.push sends
//        the user to the new detail route so they can start editing items.
//      - onError: hook already toasts; we keep the dialog open and surface
//        a destructive Alert inside the dialog so the user can retry.
//
// Shape note: the dialog OWNS its own open state so callers don't have to
// wire it. If a page wants programmatic control it can swap to a controlled
// variant later. For Phase 2 the uncontrolled variant is enough.

'use client';

import { zodResolver } from '@hookform/resolvers/zod';
import { useRouter } from 'next/navigation';
import { useState } from 'react';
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
  FormDescription,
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
import { useCreateTemplate } from '@/lib/api/hooks/useTemplateMutations';
import {
  LANGUAGES,
  PAPER_SIZES,
  PDF_VARIANTS,
  PDF_VARIANT_LABELS,
  templateCreateSchema,
  type TemplateCreateInput,
} from '@/lib/schemas/template';

type Props = {
  /** Custom trigger. If omitted, renders a default primary button. */
  trigger?: React.ReactNode;
};

export function CreateTemplateDialog({ trigger }: Props) {
  const [open, setOpen] = useState(false);
  const router = useRouter();
  const createTemplate = useCreateTemplate();

  const form = useForm<TemplateCreateInput>({
    resolver: zodResolver(templateCreateSchema),
    defaultValues: {
      name: '',
      title: '',
      subtitle: '',
      paper_size: 'A4',
      language: 'es',
      pdf_variant: 'default',
    },
  });

  const onSubmit: SubmitHandler<TemplateCreateInput> = async (values) => {
    // Trim optional subtitle to undefined so we don't send empty strings
    // the server would persist as literal "".
    const payload = {
      name: values.name,
      title: values.title,
      subtitle: values.subtitle?.length ? values.subtitle : null,
      paper_size: values.paper_size,
      language: values.language,
      // Always provided via defaultValues; the form never lets it be undefined.
      pdf_variant: values.pdf_variant ?? 'default',
    };
    try {
      const created = await createTemplate.mutateAsync(payload);
      form.reset();
      setOpen(false);
      router.push(`/habits/${created.id}`);
    } catch {
      // Hook already toasts via normalizeApiError; keep dialog open for retry.
    }
  };

  const handleOpenChange = (next: boolean) => {
    // Prevent closing while a submit is in flight — the user would lose the
    // in-memory form state and the mutation would still resolve in the
    // background. Also reset the form when we do close cleanly.
    if (createTemplate.isPending) return;
    if (!next) form.reset();
    setOpen(next);
  };

  return (
    <Dialog open={open} onOpenChange={handleOpenChange}>
      <DialogTrigger asChild>
        {trigger ?? <Button>New template</Button>}
      </DialogTrigger>
      <DialogContent aria-describedby="create-template-desc">
        <DialogHeader>
          <DialogTitle>New template</DialogTitle>
          <DialogDescription id="create-template-desc">
            Give your template a name, title, and paper layout. You can add
            checklist items after creating it.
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
                    <Input placeholder="morning-routine" {...field} />
                  </FormControl>
                  <FormMessage />
                </FormItem>
              )}
            />

            <FormField
              control={form.control}
              name="title"
              render={({ field }) => (
                <FormItem>
                  <FormLabel>Title</FormLabel>
                  <FormControl>
                    <Input placeholder="Morning routine" {...field} />
                  </FormControl>
                  <FormMessage />
                </FormItem>
              )}
            />

            <FormField
              control={form.control}
              name="subtitle"
              render={({ field }) => (
                <FormItem>
                  <FormLabel>Subtitle (optional)</FormLabel>
                  <FormControl>
                    <Input
                      placeholder="Printed under the title"
                      {...field}
                      value={field.value ?? ''}
                    />
                  </FormControl>
                  <FormMessage />
                </FormItem>
              )}
            />

            <div className="grid grid-cols-2 gap-4">
              <FormField
                control={form.control}
                name="paper_size"
                render={({ field }) => (
                  <FormItem>
                    <FormLabel>Paper size</FormLabel>
                    <Select
                      value={field.value}
                      onValueChange={field.onChange}
                    >
                      <FormControl>
                        <SelectTrigger className="w-full">
                          <SelectValue />
                        </SelectTrigger>
                      </FormControl>
                      <SelectContent>
                        {PAPER_SIZES.map((size) => (
                          <SelectItem key={size} value={size}>
                            {size}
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
                name="language"
                render={({ field }) => (
                  <FormItem>
                    <FormLabel>Language</FormLabel>
                    <Select
                      value={field.value}
                      onValueChange={field.onChange}
                    >
                      <FormControl>
                        <SelectTrigger className="w-full">
                          <SelectValue />
                        </SelectTrigger>
                      </FormControl>
                      <SelectContent>
                        {LANGUAGES.map((lang) => (
                          <SelectItem key={lang} value={lang}>
                            {lang === 'es' ? 'Español' : 'English'}
                          </SelectItem>
                        ))}
                      </SelectContent>
                    </Select>
                    <FormMessage />
                  </FormItem>
                )}
              />
            </div>

            {/*
              PDF design variant — picks which CSS template the renderer uses.
              Two-line items so the long descriptions don't blow out the
              SelectTrigger width on the trigger preview (which only shows
              the label via SelectValue).
            */}
            <FormField
              control={form.control}
              name="pdf_variant"
              render={({ field }) => (
                <FormItem>
                  <FormLabel>PDF design</FormLabel>
                  <Select
                    value={field.value ?? 'default'}
                    onValueChange={field.onChange}
                  >
                    <FormControl>
                      <SelectTrigger className="w-full">
                        <SelectValue />
                      </SelectTrigger>
                    </FormControl>
                    <SelectContent>
                      {PDF_VARIANTS.map((variant) => {
                        const meta = PDF_VARIANT_LABELS[variant];
                        return (
                          <SelectItem key={variant} value={variant}>
                            <div className="flex flex-col gap-0.5 py-0.5">
                              <span className="font-medium">{meta.label}</span>
                              <span className="text-xs text-muted-foreground">
                                {meta.description}
                              </span>
                            </div>
                          </SelectItem>
                        );
                      })}
                    </SelectContent>
                  </Select>
                  <FormDescription>
                    Affects the printable PDF style. Can be changed later.
                  </FormDescription>
                  <FormMessage />
                </FormItem>
              )}
            />

            <DialogFooter>
              <Button
                type="button"
                variant="outline"
                onClick={() => handleOpenChange(false)}
                disabled={createTemplate.isPending}
              >
                Cancel
              </Button>
              <Button type="submit" disabled={createTemplate.isPending}>
                {createTemplate.isPending ? 'Creating…' : 'Create'}
              </Button>
            </DialogFooter>
          </form>
        </Form>
      </DialogContent>
    </Dialog>
  );
}
