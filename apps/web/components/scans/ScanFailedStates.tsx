// ScanFailedStates — terminal-error view for the scan wizard (M7 Phase 4,
// task 4.6).
//
// Three first-class error reasons emitted by the BackgroundTask + one fallback,
// per spec ``error-handling-a`` and the ``failed`` branch of design #624:
//
//   - `qr_not_detected`   — pyzbar couldn't find a QR (blurry / occluded /
//                           cropped photo). Tell the user to re-shoot.
//   - `qr_unknown_page`   — QR decoded but the embedded UUID isn't a page
//                           the current user owns. Re-shoot a different page
//                           (or warn the user they're scanning someone else's
//                           print).
//   - `cv_no_signal`      — CV ran but couldn't classify any checkbox with
//                           confidence above the empty threshold. The
//                           checkboxes were illegible. Offer "review manually"
//                           (which moves the wizard to the M4 path).
//   - default             — unknown error code (e.g. internal_error). Generic
//                           "scan failed, try again" copy.
//
// Both the FE and BE lean on these stable codes (the BE writes them into
// `scans.error`, the FE reads from `scan.error` here). New codes added in
// future milestones surface via the default branch automatically.

'use client';

import { AlertCircle } from 'lucide-react';

import { Button } from '@/components/ui/button';
import { Card, CardContent } from '@/components/ui/card';

type Props = {
  /** The stable error code from `scan.error`. May be null/undefined (e.g.
   *  the wizard hit a client-side timeout); we render the generic copy in
   *  that case. */
  error: string | null | undefined;
  /** Triggers the wizard's `failed → idle` transition. The component does
   *  NOT do navigation itself — the wizard owns routing. */
  onRetry: () => void;
  /** Optional — if provided, the `cv_no_signal` branch shows a secondary
   *  "Revisar manualmente" button that bypasses CV and lets the user fill
   *  the checkboxes by hand. The wizard wires this to a state transition
   *  that surfaces an empty raw_cv into ScanReview. */
  onReviewManually?: () => void;
};

type FailedCopy = {
  title: string;
  body: string;
  retryLabel: string;
  /** Optional secondary button label. Currently only `cv_no_signal` uses
   *  this; other codes leave it null and only render Retry. */
  secondaryLabel?: string;
};

const COPY_BY_REASON: Record<string, FailedCopy> = {
  qr_not_detected: {
    title: 'No se encontró el código QR',
    body:
      'Asegurate de que la cámara enfoque toda la página, sin reflejos. ' +
      'El código QR tiene que verse entero en la foto.',
    retryLabel: 'Probar de nuevo',
  },
  qr_unknown_page: {
    title: 'Esta página no está asociada a tu cuenta',
    body:
      'Verificá que estás escaneando una página que generaste vos. ' +
      'Si imprimiste varias, tomá la foto de una página distinta.',
    retryLabel: 'Probar con otra página',
  },
  cv_no_signal: {
    title: 'No se pudieron leer los checkboxes',
    body:
      'La foto salió borrosa o con poca luz. Probá de nuevo con mejor ' +
      'iluminación, o completá la página manualmente.',
    retryLabel: 'Probar de nuevo',
    secondaryLabel: 'Revisar manualmente',
  },
};

const DEFAULT_COPY: FailedCopy = {
  title: 'Falló el escaneo',
  body: 'Algo salió mal procesando la foto. Intentá de nuevo.',
  retryLabel: 'Probar de nuevo',
};

export function ScanFailedStates({ error, onRetry, onReviewManually }: Props) {
  const copy = (error && COPY_BY_REASON[error]) || DEFAULT_COPY;
  const showSecondary =
    !!copy.secondaryLabel && error === 'cv_no_signal' && !!onReviewManually;

  return (
    <Card data-testid="scan-failed">
      <CardContent className="flex flex-col items-start gap-3 py-6">
        <div className="flex items-center gap-2 text-destructive">
          <AlertCircle className="size-4" aria-hidden />
          <p className="font-heading font-medium">{copy.title}</p>
        </div>
        <p className="text-sm text-muted-foreground">{copy.body}</p>
        <div className="flex flex-wrap gap-2">
          <Button
            type="button"
            variant="default"
            onClick={onRetry}
            aria-label={copy.retryLabel}
          >
            {copy.retryLabel}
          </Button>
          {showSecondary ? (
            <Button
              type="button"
              variant="outline"
              onClick={onReviewManually}
              aria-label={copy.secondaryLabel}
            >
              {copy.secondaryLabel}
            </Button>
          ) : null}
        </div>
      </CardContent>
    </Card>
  );
}
