// /scan — page-agnostic Quick Scan route (Phase 1 follow-up to M7).
//
// What this delivers (vs the existing
// `/challenges/[id]/pages/[pageId]/scan` wizard):
//
//   - The user lands on /scan WITHOUT having to navigate into a
//     specific challenge/page first. The QR on the printed page tells
//     the backend which page this scan belongs to (scan_processor's
//     QR resolution step). All of this is already supported by the
//     backend — `scans.page_instance_id` has been NULLABLE since
//     migration 0005, and POST /api/v1/scans accepts an `image`-only
//     multipart body.
//   - When CV finishes with high confidence on every item, we
//     auto-confirm via PATCH /scans/{id}/confirm and surface a sonner
//     toast `"Día <challenge_day> registrado ✓"`. Optimistic-feeling
//     even though we waited for the BG task — the user only ever
//     sees "took a photo" → toast.
//   - When CV finishes with at least one low-confidence (or ambiguous)
//     item, we redirect to the existing review wizard so the user
//     gets the per-item editable UI instead of a silent wrong-write.
//   - When CV fails entirely (no QR, unknown page, no signal), we
//     render `ScanFailedStates` inline so the user can retry without
//     leaving the route.
//
// What this is NOT:
//   - This is NOT a replacement for the wizard route. The wizard is
//     the review fallback we redirect into; we don't touch its code.
//   - This does NOT introduce `getUserMedia` or jsQR — `<input
//     type="file" capture="environment">` opens the back camera
//     natively, the QR is decoded server-side via pyzbar (ADR-030).
//
// State machine (intentionally tiny — not xstate):
//   idle → uploading → polling → { auto_confirming → done }
//                              → { redirect_review → (navigate away) }
//                              → failed → idle
//
// "auto_confirming" is a brief transient — once the confirm mutation
// resolves we fire the toast and either go back to /scan idle (so the
// user can scan another page right away) or stay on a "done" screen.
// We pick "stay on /scan idle" because the FAB-driven UX is built for
// quick-fire captures.

'use client';

import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { useEffect, useRef, useState } from 'react';
import { CheckCircle2 } from 'lucide-react';
import { toast } from 'sonner';

import { ScanFailedStates } from '@/components/scans/ScanFailedStates';
import { ScanUpload } from '@/components/scans/ScanUpload';
import { Button } from '@/components/ui/button';
import { Card, CardContent } from '@/components/ui/card';
import { useScan } from '@/lib/api/hooks/useScans';
import { usePage } from '@/lib/api/hooks/usePages';
import { api } from '@/lib/api/client';
import { normalizeApiError } from '@/lib/api/errors';
import {
  buildAutoConfirmValues,
  shouldAutoConfirm,
} from '@/lib/scanConfidence';

// Local state machine. We deliberately don't reuse the wizard's
// `WizardStep` union because the Quick Scan route has different
// transitions — most notably the "auto_confirming" branch and the
// redirect-to-wizard branch.
type QuickStep =
  | { kind: 'idle' }
  | { kind: 'uploading' }
  | { kind: 'polling'; scanId: string }
  | { kind: 'auto_confirming'; scanId: string; pageId: string }
  | {
      kind: 'redirect_review';
      scanId: string;
      challengeId: string;
      pageId: string;
    }
  | { kind: 'failed'; scanId: string | null; reason: string }
  | { kind: 'done'; scanId: string };

export default function QuickScanPage() {
  const router = useRouter();

  const [step, setStep] = useState<QuickStep>({ kind: 'idle' });
  // The PATCH /confirm call is one-shot per scan; we don't want to
  // re-fire it on rerenders. A ref tracks the scan_ids we've already
  // dispatched a confirm for.
  const confirmedRef = useRef<Set<string>>(new Set());

  // Polling: enabled while the wizard is in `polling` (waiting for
  // the BG task to finish) OR `auto_confirming` (we want fresh data
  // for the optimistic toast / the page details).
  const scanIdForPoll =
    step.kind === 'polling' || step.kind === 'auto_confirming'
      ? step.scanId
      : '';
  const scanQuery = useScan(scanIdForPoll);

  // Page hook — only enabled once we have a page_id from the resolved
  // scan. Drives the toast copy ("Día 5 registrado") and the "Editar"
  // deep link target.
  const pageId =
    step.kind === 'auto_confirming' || step.kind === 'redirect_review'
      ? step.pageId
      : '';
  const pageQuery = usePage(pageId);

  // Document title — small QoL detail, matches the wizard route.
  useEffect(() => {
    document.title = 'Escanear · Daymark';
  }, []);

  // Effect: react to the upload mutation result. We could just await
  // inside the onUploaded callback, but that ties the state machine
  // to a Promise — using effects keeps the transitions purely
  // declarative.
  useEffect(() => {
    if (step.kind !== 'polling') return;
    const data = scanQuery.data;
    if (!data) return;

    // Still in flight — keep polling. The hook handles cadence.
    if (
      data.processing_status === 'pending' ||
      data.processing_status === 'processing'
    ) {
      return;
    }

    // Failed branch — surface ScanFailedStates inline.
    if (data.processing_status === 'failed') {
      setStep({
        kind: 'failed',
        scanId: step.scanId,
        reason: data.error ?? 'unknown',
      });
      return;
    }

    // Defensive: completed/needs_review without a resolved page is a
    // server bug. Treat as failed so the user has a path forward.
    if (!data.page_instance_id) {
      setStep({
        kind: 'failed',
        scanId: step.scanId,
        reason: 'cv_no_signal',
      });
      return;
    }

    // needs_review → always redirect to the wizard review UI; the
    // pipeline ITSELF flagged uncertainty.
    if (data.processing_status === 'needs_review') {
      // We don't know challenge_id from the scan envelope alone, but
      // the page query (started below) will fill it in. Park in a
      // transient state and let the page query effect handle the nav.
      setStep({
        kind: 'redirect_review',
        scanId: step.scanId,
        // Placeholder — the redirect effect waits for the page query
        // to populate challengeId.
        challengeId: '',
        pageId: data.page_instance_id,
      });
      return;
    }

    // completed → check confidence. Auto-confirm or redirect.
    if (data.processing_status === 'completed') {
      const autoConfirmable = shouldAutoConfirm(data.raw_cv);
      if (autoConfirmable) {
        setStep({
          kind: 'auto_confirming',
          scanId: step.scanId,
          pageId: data.page_instance_id,
        });
      } else {
        setStep({
          kind: 'redirect_review',
          scanId: step.scanId,
          challengeId: '',
          pageId: data.page_instance_id,
        });
      }
    }
  }, [scanQuery.data, step]);

  // Effect: redirect-review handler. Wait until the page query gives us
  // the challenge_id, then push to the wizard. Once we navigate, the
  // /scan route unmounts and React Query stops polling automatically.
  useEffect(() => {
    if (step.kind !== 'redirect_review') return;
    const page = pageQuery.data;
    if (!page) return; // wait for the page query
    const challengeId = page.challenge_id;
    if (!challengeId) return;
    // Forward to the existing wizard. We pass scanId via query string
    // so a future refinement can pre-populate the polling step there.
    router.replace(
      `/challenges/${challengeId}/pages/${step.pageId}/scan?scanId=${step.scanId}`,
    );
  }, [pageQuery.data, step, router]);

  // Effect: auto-confirm handler. Fires PATCH /confirm once per scan,
  // then surfaces the toast and resets to idle.
  useEffect(() => {
    if (step.kind !== 'auto_confirming') return;
    const scan = scanQuery.data;
    const page = pageQuery.data;
    if (!scan || !page) return;
    if (confirmedRef.current.has(step.scanId)) return;
    confirmedRef.current.add(step.scanId);

    const values = buildAutoConfirmValues(scan.raw_cv);
    if (values.length === 0) {
      // Shouldn't happen — shouldAutoConfirm rejects empty raw_cv —
      // but if we got here anyway, fall through to review.
      setStep({
        kind: 'redirect_review',
        scanId: step.scanId,
        challengeId: page.challenge_id,
        pageId: page.id,
      });
      return;
    }

    (async () => {
      try {
        const { data, error } = await api.PATCH(
          '/api/v1/scans/{scan_id}/confirm',
          {
            params: { path: { scan_id: step.scanId } },
            body: { values, delete_image_on_confirm: false },
          },
        );
        if (error || !data) {
          throw new Error(normalizeApiError(error));
        }
        // Toast copy: "Día N registrado ✓". The `Editar` action takes
        // the user to the page-detail route (NOT the scan wizard) —
        // that's where the per-item PageItemRow form lives so the user
        // can override the auto-confirmed values manually.
        toast.success(`Día ${page.challenge_day} registrado ✓`, {
          duration: 10_000,
          action: {
            label: 'Editar',
            onClick: () => {
              router.push(
                `/challenges/${page.challenge_id}/pages/${page.id}`,
              );
            },
          },
        });
        setStep({ kind: 'done', scanId: step.scanId });
      } catch (err) {
        // PATCH failed — fall back to review so the user can manually
        // confirm and not lose the upload. Sonner doesn't double-toast
        // because we don't hand this through the useConfirmScan hook.
        toast.error(
          err instanceof Error
            ? err.message
            : 'No se pudo guardar el escaneo',
        );
        setStep({
          kind: 'redirect_review',
          scanId: step.scanId,
          challengeId: page.challenge_id,
          pageId: page.id,
        });
      }
    })();
  }, [scanQuery.data, pageQuery.data, step, router]);

  // Reset helper — used by ScanFailedStates' Retry and by the "done"
  // screen's "Escanear otra" button.
  const reset = () => {
    setStep({ kind: 'idle' });
  };

  return (
    <div className="flex flex-col gap-6">
      <header className="flex flex-col gap-2">
        <h1 className="font-heading text-2xl font-semibold tracking-tight">
          Escanear página
        </h1>
        <p className="text-sm text-muted-foreground">
          Apuntá la cámara a la página entera, asegurate de que el QR
          se vea, y listo. La página se identifica sola.
        </p>
      </header>

      {step.kind === 'idle' ? (
        <Card>
          <CardContent className="flex flex-col items-stretch gap-3 py-6">
            {/*
              ScanUpload's `pageId`/`challengeId` props are kept for
              future-compat with the wizard but unused for the upload
              endpoint itself (multipart only sends the file). We pass
              empty strings to satisfy the types — they're forwarded
              into the hook but never read.
            */}
            <ScanUpload
              pageId=""
              challengeId=""
              onUploaded={(scanId) =>
                setStep({ kind: 'polling', scanId })
              }
            />
          </CardContent>
        </Card>
      ) : null}

      {step.kind === 'polling' ||
      step.kind === 'auto_confirming' ||
      step.kind === 'redirect_review' ? (
        <Card>
          <CardContent
            className="flex flex-col items-center gap-3 py-10 text-center"
            data-testid="scan-quick-progress"
          >
            <div
              className="size-10 animate-spin rounded-full border-4 border-foreground/20 border-t-foreground/70"
              role="status"
              aria-label="Procesando foto"
            />
            <p className="font-heading text-base font-medium">
              {step.kind === 'auto_confirming'
                ? 'Guardando…'
                : 'Procesando la foto…'}
            </p>
            <p className="max-w-sm text-sm text-muted-foreground">
              Estamos leyendo el código QR y los checkboxes. Esto suele
              tardar unos segundos.
            </p>
          </CardContent>
        </Card>
      ) : null}

      {step.kind === 'failed' ? (
        <ScanFailedStates
          error={step.reason}
          onRetry={reset}
          onReviewManually={() => {
            // For the page-agnostic flow we don't have a page_id when
            // CV fails entirely — the QR is what would have given us
            // one. Surface a "scan another" path instead of trying to
            // navigate into a manual edit screen.
            reset();
          }}
        />
      ) : null}

      {step.kind === 'done' ? (
        <Card>
          <CardContent className="flex flex-col items-start gap-3 py-6">
            <div className="flex items-center gap-2 text-foreground">
              <CheckCircle2 className="size-5 text-primary" aria-hidden />
              <p className="font-heading font-medium">Listo</p>
            </div>
            <p className="text-sm text-muted-foreground">
              Los checkboxes se cargaron en la página. Tocá la
              notificación para editar, o escaneá otra.
            </p>
            <div className="flex gap-2">
              <Button type="button" variant="default" onClick={reset}>
                Escanear otra
              </Button>
              <Button asChild variant="outline">
                <Link href="/">Volver al inicio</Link>
              </Button>
            </div>
          </CardContent>
        </Card>
      ) : null}
    </div>
  );
}
