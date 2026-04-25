// TemplateMetadataForm — edits the top-level fields of a template
// (name, title, subtitle, paper_size, language) via PATCH.
//
// ADR-018 contract:
//   - ONE RHF form with ONE explicit Save button. No autosave, no per-field
//     commits. The save button is disabled until the form is dirty AND valid.
//   - Item editing lives in a SEPARATE set of per-row RHF forms
//     (TemplateItemRow) — those have their own Save buttons. Keep them apart.
//
// Flow:
//   - defaultValues built from the template prop. The server normalizes nulls
//     on subtitle, so we coerce `null` → '' for the text input. On submit we
//     reverse the coercion so empty strings clear the column.
//   - mutation.mutateAsync → toast + invalidation happens inside the hook.
//   - On success we call form.reset(values) so `isDirty` flips back to false
//     and the Save button re-disables until the user edits again.

'use client';

import { zodResolver } from '@hookform/resolvers/zod';
import { useForm, type SubmitHandler } from 'react-hook-form';

import { Button } from '@/components/ui/button';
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
import type { TemplateRead } from '@/lib/api/hooks/useTemplate';
import { useUpdateTemplate } from '@/lib/api/hooks/useTemplateMutations';
import type { components } from '@/lib/api/schema';
import {
  LANGUAGES,
  PAPER_SIZES,
  PDF_VARIANTS,
  PDF_VARIANT_LABELS,
  templateUpdateSchema,
  type TemplateUpdateInput,
} from '@/lib/schemas/template';

type TemplateUpdateBody = components['schemas']['TemplateUpdate'];

type Props = {
  template: TemplateRead;
};

// Narrow the server-side paper_size (A4 | Letter | A5) to the client-side
// closed set (A4 | Letter). ADR/Phase 2 decision: v1 UI does NOT expose A5
// even though the server accepts it. If a pre-existing template was created
// with A5 we still want the UI to render — so we fall back to A4 in the form
// and let the user choose explicitly. The server won't bump version unless
// the value actually changes.
function clampPaperSize(
  v: TemplateRead['paper_size'],
): (typeof PAPER_SIZES)[number] {
  return v === 'A4' || v === 'Letter' ? v : 'A4';
}

export function TemplateMetadataForm({ template }: Props) {
  const update = useUpdateTemplate(template.id);

  const form = useForm<TemplateUpdateInput>({
    resolver: zodResolver(templateUpdateSchema),
    defaultValues: {
      name: template.name,
      title: template.title,
      subtitle: template.subtitle ?? '',
      paper_size: clampPaperSize(template.paper_size),
      language: template.language,
      pdf_variant: template.pdf_variant,
    },
  });

  const onSubmit: SubmitHandler<TemplateUpdateInput> = async (values) => {
    // Collapse empty subtitle to null so the server clears the column
    // instead of persisting a literal empty string.
    const body: TemplateUpdateBody = {
      name: values.name,
      title: values.title,
      subtitle: values.subtitle && values.subtitle.length > 0
        ? values.subtitle
        : null,
      paper_size: values.paper_size,
      language: values.language,
      pdf_variant: values.pdf_variant,
    };
    try {
      await update.mutateAsync(body);
      // Reset form with the submitted values so isDirty goes back to false
      // and the Save button re-disables.
      form.reset(values);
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
          name="title"
          render={({ field }) => (
            <FormItem>
              <FormLabel>Title</FormLabel>
              <FormControl>
                <Input {...field} value={field.value ?? ''} />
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
                <Input {...field} value={field.value ?? ''} />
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
                  value={field.value ?? 'A4'}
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
                  value={field.value ?? 'es'}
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
          PDF variant — same control + copy as the create dialog. Switching it
          flips formState.isDirty so the Save button enables.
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
                Affects the printable PDF style. Re-render any existing pages
                after changing this.
              </FormDescription>
              <FormMessage />
            </FormItem>
          )}
        />

        <div className="flex items-center justify-end gap-2">
          <Button type="submit" disabled={disabled}>
            {update.isPending ? 'Saving…' : 'Save'}
          </Button>
        </div>
      </form>
    </Form>
  );
}
