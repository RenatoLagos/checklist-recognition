// Hand-written Zod schemas for ItemResult upsert payloads (ADR-016).
//
// The server (PUT /api/v1/pages/{page_id}/items/{template_item_id}) accepts
// exactly-one of value_bool/value_text/value_number per ADR-021. The DB
// CHECK and the Pydantic validator both enforce it; a violation returns 422.
//
// On the client we keep the schemas PERMISSIVE at the Zod layer and push
// the type-match / exactly-one enforcement to the row-level form logic
// (ADR-018 — per-row RHF + explicit Save). Three dedicated schemas keep
// each row's form generic tight and let the submit button know WHICH
// value field to send.
//
// Phase 2 deviation propagation (#349): the server rejects `value_text=""`
// with 422 and the message "DELETE to clear". The client must either:
//   - omit `value_text` / send a clean DELETE to clear a text field, OR
//   - send a non-empty string to write one.
// The schemas below reflect that: empty strings fail validation with a
// message that nudges the user toward a non-destructive state.
//
// No `.default()` per the Zod v4 + RHF v5 incompatibility (see page.ts).

import { z } from 'zod';

export const itemResultBooleanSchema = z.object({
  value_bool: z.boolean(),
});

export type ItemResultBooleanInput = z.infer<typeof itemResultBooleanSchema>;

// Text values: non-empty trimmed string. Empty string is NOT a valid write;
// the UI clears a text field by calling DELETE (to be wired in Phase 4/5).
// Bound mirrors value_text DB column (TEXT, no explicit length cap on the
// server yet — 1024 is a pragmatic ceiling that also matches Template
// description bounds).
export const itemResultTextSchema = z.object({
  value_text: z
    .string()
    .trim()
    .min(1, 'Value is required (leave blank and Save deletes the entry)')
    .max(1024, 'Value must be 1024 characters or fewer'),
});

export type ItemResultTextInput = z.infer<typeof itemResultTextSchema>;

// Number values: server accepts string | number at the wire (Pydantic
// Decimal), but RHF + <input type="number"> yields a JS number. We keep
// Zod's input type as `number` for ergonomic form typing and let the
// hook serialize it to a string if needed. Finite guard blocks NaN/±Inf
// which <input type="number"> can emit when the field is blanked.
export const itemResultNumberSchema = z.object({
  value_number: z
    .number({ message: 'Value must be a number' })
    .finite('Value must be a finite number'),
});

export type ItemResultNumberInput = z.infer<typeof itemResultNumberSchema>;
