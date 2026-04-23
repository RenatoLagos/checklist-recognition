// Normalize a FastAPI error body to a single user-facing string.
//
// The Daymark API returns errors in TWO shapes (per M2 archive):
//
//   1. Plain string detail (raised via `HTTPException(detail=str)`):
//        { "detail": "Template not found" }
//
//   2. Pydantic validation detail (array of error objects, 422 only):
//        { "detail": [{ "type":..., "loc":..., "msg":..., "input":..., "ctx":... }, ...] }
//
// Both are legal per RFC 7807-ish FastAPI conventions. The UI should never
// render the second form as JSON — it needs a single string.
//
// This helper is the single coercion point. Call it at every toast/error
// surface so the rest of the app only deals with `string`.
//
// Contract (per D7):
//   - Always returns a non-empty string.
//   - If the body is unrecognizable, returns a generic "Something went wrong".
//   - Does NOT throw.

type ValidationErrorItem = {
  loc?: ReadonlyArray<string | number>;
  msg?: string;
  type?: string;
};

export type ApiErrorBody =
  | { detail?: string }
  | { detail?: ReadonlyArray<ValidationErrorItem> }
  | null
  | undefined
  | unknown;

const GENERIC = 'Something went wrong. Please try again.';

function formatValidationItem(item: ValidationErrorItem): string {
  const msg = typeof item.msg === 'string' && item.msg.length > 0
    ? item.msg
    : 'Invalid value';
  const locParts = Array.isArray(item.loc) ? item.loc : [];
  // Drop the first element ("body" / "path" / "query") and join the rest.
  // "body.title" is more useful than "title" when multiple fields fail.
  const fieldPath = locParts.slice(1).join('.');
  return fieldPath ? `${fieldPath}: ${msg}` : msg;
}

/**
 * Coerce a FastAPI-style error body into a single human-readable string.
 *
 * Examples:
 *   normalizeApiError({ detail: "Not found" }) === "Not found"
 *   normalizeApiError({ detail: [{ loc: ["body", "title"], msg: "too short" }] })
 *     === "title: too short"
 *   normalizeApiError(undefined) === "Something went wrong. Please try again."
 */
export function normalizeApiError(body: ApiErrorBody): string {
  if (!body || typeof body !== 'object') {
    return GENERIC;
  }

  const detail = (body as { detail?: unknown }).detail;

  if (typeof detail === 'string' && detail.length > 0) {
    return detail;
  }

  if (Array.isArray(detail) && detail.length > 0) {
    return detail
      .map((item) => formatValidationItem(item as ValidationErrorItem))
      .join('; ');
  }

  return GENERIC;
}
