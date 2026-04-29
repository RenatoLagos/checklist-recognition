// ScanUpload — first step of the scan wizard (M7 Phase 4, task 4.4).
//
// One-job component: prompt the user for an image, fire the multipart upload,
// and hand the new `scan_id` up to the parent state machine.
//
// Why a plain `<input type="file">` and not a dropzone:
//   - Mobile-first product: the typical user is taking a photo of a printed
//     page with their phone. `accept="image/*" capture="environment"` opens
//     the back camera by default on Android Chrome / iOS Safari (per
//     ADR-044). Desktop users get the file picker as a graceful fallback.
//   - The polish backlog calls out drag-drop as a nice-to-have (post-M7);
//     we ship the file input alone here.
//
// Loading / error UX:
//   - While the mutation is pending the input is disabled and the button
//     label switches to "Subiendo…". The entire screen is wired to a single
//     mutation, so we don't need a separate spinner overlay.
//   - Errors flow through the hook's sonner toast (normalizeApiError on the
//     hook side); this component never renders inline error copy. Keeping
//     toasts as the single error surface matches the other M5/M6 buttons.
//
// State contract:
//   - On 202 the hook returns `{ scan_id, processing_status: 'pending' }`;
//     we forward `scan_id` to `onUploaded`. The parent state machine
//     transitions `idle → polling`.

'use client';

import { useRef, useState, type ChangeEvent } from 'react';

import { Button } from '@/components/ui/button';
import {
  translateUploadError,
  useUploadScan,
} from '@/lib/api/hooks/useScanMutations';

type Props = {
  /** Forwarded for the eventual server-derived URL (currently unused —
   *  the upload endpoint reads pageId from the QR, not the URL). Kept for
   *  symmetry with `ScanReview` / `ScanFailedStates` so the wizard can pass
   *  context through. */
  pageId: string;
  challengeId: string;
  /** Called with the freshly-created `scan_id` after a 202 response. */
  onUploaded: (scanId: string) => void;
};

export function ScanUpload({ onUploaded }: Props) {
  const upload = useUploadScan();
  const inputRef = useRef<HTMLInputElement>(null);
  // Keep the picked filename around so the UI shows what's being uploaded
  // — without it the file input clears visually as soon as a click handler
  // runs and the user has no feedback that anything happened.
  const [pickedName, setPickedName] = useState<string | null>(null);

  const handleChange = async (event: ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0];
    if (!file) return;
    setPickedName(file.name);

    try {
      const result = await upload.mutateAsync({ file });
      onUploaded(result.scan_id);
    } catch {
      // Error already surfaced via sonner toast (hook's onError). We just
      // reset the input so the user can re-pick — leaving the same File
      // selected silently fails the next click.
      if (inputRef.current) inputRef.current.value = '';
      setPickedName(null);
    }
  };

  const handleButtonClick = () => {
    inputRef.current?.click();
  };

  return (
    <div className="flex flex-col items-stretch gap-3">
      <input
        ref={inputRef}
        type="file"
        accept="image/*"
        // `capture="environment"` is the back-camera hint. iOS Safari is
        // partially supported (some versions show a "Take Photo or Choose
        // From Library" prompt — both reach this onChange).
        capture="environment"
        // Visually hidden — we use the styled Button trigger below for a
        // consistent look across the M5+ pages, but keep the input in the
        // tree so its onChange fires.
        className="sr-only"
        onChange={handleChange}
        disabled={upload.isPending}
        aria-label="Subir foto de la página"
        data-testid="scan-upload-input"
      />

      <Button
        type="button"
        variant="default"
        size="lg"
        onClick={handleButtonClick}
        disabled={upload.isPending}
        aria-label="Tomar o elegir foto"
      >
        {upload.isPending ? 'Subiendo…' : 'Tomar o elegir foto'}
      </Button>

      {pickedName ? (
        <p className="text-xs text-muted-foreground" data-testid="scan-upload-filename">
          Archivo: <span className="font-medium">{pickedName}</span>
        </p>
      ) : (
        <p className="text-xs text-muted-foreground">
          Apuntá la cámara a toda la página, sin reflejos. La foto debe ser
          JPG o PNG y mostrar el código QR entero.
        </p>
      )}

      {/*
        Inline error pane — sonner toasts disappear after a few seconds, so
        a user who looks away misses the feedback. Render the same message
        here too so the error is visible until the next pick.
      */}
      {upload.isError && upload.error ? (
        <div
          role="alert"
          data-testid="scan-upload-error"
          className="rounded-lg border border-destructive/40 bg-destructive/5 p-3 text-sm text-destructive"
        >
          <p className="font-medium">No se pudo subir la foto</p>
          <p className="mt-1 text-xs">
            {translateUploadError(upload.error.message)}
          </p>
        </div>
      ) : null}
    </div>
  );
}
