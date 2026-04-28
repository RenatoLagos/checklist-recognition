// /challenges/[id]/pages/[pageId]/scan — scan-pipeline wizard route (M7
// Phase 4, task 4.3).
//
// Single client component that drives the scan wizard state machine
// (per design #624):
//
//   idle → uploading → polling → reviewing → confirming → done
//                  ↓        ↓            ↓
//               failed   failed       failed
//
// Server state vs. wizard state:
//   - The scan row is SERVER state (managed by React Query — `useScan`
//     polls the GET endpoint until terminal).
//   - The wizard step is CLIENT state (a small union type stored in
//     `useState`). The two are intentionally NOT merged: the scan row
//     answers "what is the BG task doing?" while the wizard step answers
//     "what is the user looking at?". They sync via `useEffect`.
//
// We deliberately keep the state machine inline as a discriminated union
// rather than reach for xstate — see ADR design #624 for the rationale.
//
// Failure routing:
//   The polling hook surfaces `processing_status === 'failed'` plus a
//   `scan.error` code. The effect maps that to `state.kind = 'failed'`.
//   The user's Retry button restarts the wizard at `idle` (input cleared).
//
// Manual-review fallback (cv_no_signal):
//   When CV ran but found no readable checkboxes, we let the user skip
//   directly to ScanReview with empty raw_cv — the row defaults all
//   booleans to false, the user fills them in. The scan row stays at
//   `failed`, but PATCH /confirm rejects unreviewable scans (422
//   `scan_not_reviewable`). For M7 we surface this via the FE link to
//   the manual M4 path instead — clicking "Revisar manualmente"
//   navigates to the page detail which has the M4 PageItemRow form.

'use client';

import Link from 'next/link';
import { useParams, useRouter } from 'next/navigation';
import { useEffect, useState } from 'react';
import { CheckCircle2 } from 'lucide-react';

import { ScanFailedStates } from '@/components/scans/ScanFailedStates';
import { ScanReview } from '@/components/scans/ScanReview';
import { ScanUpload } from '@/components/scans/ScanUpload';
import { Button } from '@/components/ui/button';
import { Card, CardContent } from '@/components/ui/card';
import { useScan } from '@/lib/api/hooks/useScans';
import { useConfirmScan } from '@/lib/api/hooks/useScanMutations';
import { ApiError, useTemplate } from '@/lib/api/hooks/useTemplate';
import { usePage } from '@/lib/api/hooks/usePages';
import { itemRendersOnIsoDate } from '@/lib/weekdays';

type WizardStep =
  | { kind: 'idle' }
  | { kind: 'polling'; scanId: string }
  | { kind: 'reviewing'; scanId: string }
  | { kind: 'failed'; scanId: string | null; reason: string }
  | { kind: 'done'; scanId: string };

function toId(raw: string | string[] | undefined): string {
  if (!raw) return '';
  return Array.isArray(raw) ? (raw[0] ?? '') : raw;
}

function StepIndicator({ step }: { step: WizardStep }) {
  // Map wizard step to a user-friendly index. `done` lands on the last
  // step. `failed` shows the step at which the failure occurred.
  const items = ['Subir', 'Procesar', 'Revisar', 'Listo'] as const;
  const currentIndex = (() => {
    switch (step.kind) {
      case 'idle':
        return 0;
      case 'polling':
        return 1;
      case 'reviewing':
        return 2;
      case 'done':
        return 3;
      case 'failed':
        // Show the step we were at — for now collapse to "Procesar" since
        // most failures happen there. Good-enough heuristic for v1.
        return 1;
    }
  })();

  return (
    <ol className="flex items-center gap-2 text-xs text-muted-foreground" aria-label="Pasos">
      {items.map((label, i) => {
        const active = i === currentIndex;
        const done = i < currentIndex;
        return (
          <li key={label} className="flex items-center gap-2">
            <span
              className={[
                'inline-flex size-6 items-center justify-center rounded-full border text-xs',
                active ? 'border-primary bg-primary text-primary-foreground font-medium' : '',
                done ? 'border-foreground/30 text-foreground' : '',
                !active && !done ? 'border-foreground/20' : '',
              ].join(' ')}
              aria-current={active ? 'step' : undefined}
            >
              {i + 1}
            </span>
            <span className={active ? 'font-medium text-foreground' : ''}>{label}</span>
            {i < items.length - 1 ? <span aria-hidden>·</span> : null}
          </li>
        );
      })}
    </ol>
  );
}

export default function ScanWizardPage() {
  const params = useParams();
  const router = useRouter();
  const challengeId = toId(params?.id);
  const pageId = toId(params?.pageId);

  const [step, setStep] = useState<WizardStep>({ kind: 'idle' });

  // Page + template fetches — needed for ScanReview to know the boolean
  // template_items. We start them lazy (enabled=false until needed) but in
  // practice they fetch immediately because RQ has no awareness of our
  // wizard step. Acceptable cost: same data the parent /pages/[pageId]
  // page already has cached.
  const pageQuery = usePage(pageId);
  const templateId = pageQuery.data?.template_id ?? '';
  const templateQuery = useTemplate(templateId);

  // Polling: only enabled while step === 'polling' OR 'reviewing' (we
  // keep the cache warm while the user reviews so a stale-while-revalidate
  // refetch picks up server-side changes without an extra round-trip).
  const scanIdForPoll =
    step.kind === 'polling' || step.kind === 'reviewing'
      ? step.scanId
      : '';
  const scanQuery = useScan(scanIdForPoll);

  const confirm = useConfirmScan(
    step.kind === 'reviewing' || step.kind === 'done' ? step.scanId : '',
    pageId,
    challengeId,
  );

  // Effect: react to scan status changes from the polling hook. The hook
  // halts itself when `processing_status` lands in a terminal state; we
  // observe that here to flip the wizard step.
  useEffect(() => {
    if (step.kind !== 'polling') return;
    const data = scanQuery.data;
    if (!data) return;
    if (data.processing_status === 'completed' || data.processing_status === 'needs_review') {
      setStep({ kind: 'reviewing', scanId: step.scanId });
      return;
    }
    if (data.processing_status === 'failed') {
      setStep({
        kind: 'failed',
        scanId: step.scanId,
        reason: data.error ?? 'unknown',
      });
      return;
    }
    // pending / processing — keep polling. Hook handles the cadence.
  }, [scanQuery.data, step]);

  // Document title — small QoL detail consistent with the page detail
  // route. Not load-bearing.
  useEffect(() => {
    document.title = 'Escanear página · Daymark';
  }, []);

  // Page 404 short-circuit: if the page itself is gone, render a notice
  // and bail. Same pattern as the page detail route.
  if (pageQuery.isError) {
    const status = pageQuery.error instanceof ApiError ? pageQuery.error.status : undefined;
    if (status === 404) {
      return (
        <Card>
          <CardContent className="flex flex-col items-center gap-3 py-12 text-center">
            <h1 className="font-heading text-lg font-medium">Página no encontrada</h1>
            <p className="max-w-sm text-sm text-muted-foreground">
              Esta página puede haber sido eliminada.
            </p>
            <Button asChild variant="outline">
              <Link href={`/challenges/${challengeId}/pages`}>Volver a las páginas</Link>
            </Button>
          </CardContent>
        </Card>
      );
    }
  }

  return (
    <div className="flex flex-col gap-6">
      <header className="flex flex-col gap-2">
        <div className="flex items-start justify-between gap-2">
          <h1 className="font-heading text-2xl font-semibold tracking-tight">
            Escanear página
          </h1>
          <Button asChild variant="outline" size="sm">
            <Link
              href={`/challenges/${challengeId}/pages/${pageId}`}
              aria-label="Volver a la página"
            >
              Volver
            </Link>
          </Button>
        </div>
        <StepIndicator step={step} />
      </header>

      {step.kind === 'idle' ? (
        <ScanUpload
          pageId={pageId}
          challengeId={challengeId}
          onUploaded={(scanId) => setStep({ kind: 'polling', scanId })}
        />
      ) : null}

      {step.kind === 'polling' ? (
        <Card>
          <CardContent className="flex flex-col items-center gap-3 py-10 text-center">
            <div
              className="size-10 animate-spin rounded-full border-4 border-foreground/20 border-t-foreground/70"
              role="status"
              aria-label="Procesando foto"
            />
            <p className="font-heading text-base font-medium">Procesando la foto…</p>
            <p className="max-w-sm text-sm text-muted-foreground">
              Estamos leyendo el código QR y los checkboxes. Esto suele tardar
              unos segundos.
            </p>
          </CardContent>
        </Card>
      ) : null}

      {step.kind === 'reviewing' &&
      scanQuery.data &&
      templateQuery.data &&
      pageQuery.data ? (
        <ScanReview
          scan={scanQuery.data}
          templateItems={(templateQuery.data.items ?? []).filter((i) =>
            itemRendersOnIsoDate(i, pageQuery.data.iso_date),
          )}
          isSubmitting={confirm.isPending}
          onConfirm={async (values, deleteImage) => {
            try {
              await confirm.mutateAsync({
                values,
                delete_image_on_confirm: deleteImage,
              });
              setStep({ kind: 'done', scanId: step.scanId });
            } catch {
              // Toast already fired by the hook. Stay on review so the
              // user can retry without losing their picks.
            }
          }}
        />
      ) : null}

      {step.kind === 'reviewing' &&
      (!scanQuery.data || !templateQuery.data) ? (
        <Card>
          <CardContent className="flex items-center gap-3 py-6">
            <div
              className="size-5 animate-spin rounded-full border-2 border-foreground/20 border-t-foreground/70"
              role="status"
              aria-label="Cargando"
            />
            <p className="text-sm text-muted-foreground">Cargando ítems…</p>
          </CardContent>
        </Card>
      ) : null}

      {step.kind === 'failed' ? (
        <ScanFailedStates
          error={step.reason}
          onRetry={() => setStep({ kind: 'idle' })}
          onReviewManually={() => {
            // Move the user to the M4 manual fill path. We stay on this
            // route's parent page-detail (which has PageItemRow per
            // template_item).
            router.push(`/challenges/${challengeId}/pages/${pageId}`);
          }}
        />
      ) : null}

      {step.kind === 'done' ? (
        <Card>
          <CardContent className="flex flex-col items-start gap-3 py-6">
            <div className="flex items-center gap-2 text-foreground">
              <CheckCircle2 className="size-5 text-primary" aria-hidden />
              <p className="font-heading font-medium">Resultados guardados</p>
            </div>
            <p className="text-sm text-muted-foreground">
              Los checkboxes se cargaron en la página. Volvé para revisar el
              detalle.
            </p>
            <div className="flex gap-2">
              <Button asChild variant="default">
                <Link href={`/challenges/${challengeId}/pages/${pageId}`}>
                  Volver a la página
                </Link>
              </Button>
              <Button
                type="button"
                variant="outline"
                onClick={() => setStep({ kind: 'idle' })}
              >
                Escanear otra
              </Button>
            </div>
          </CardContent>
        </Card>
      ) : null}
    </div>
  );
}
