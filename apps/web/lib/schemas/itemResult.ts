// Hand-written Zod schema for ItemResult upsert payloads (ADR-016).
//
// Checkbox-only invariant (ADR-039 — promoted to v1 product invariant via
// migration 0006). The server (PUT /api/v1/pages/{page_id}/items/{template_item_id})
// accepts a single `value_bool: boolean` body. The polymorphic legs (text /
// number) were removed from the DB and the API surface — there is no
// exactly-one-of validator anymore.
//
// One row → one form → one schema. ADR-018 still holds (per-row RHF +
// explicit Save), the row's form just no longer has to pick which schema
// matches the item type.
//
// No `.default()` per the Zod v4 + RHF v5 incompatibility (see page.ts).

import { z } from 'zod';

export const itemResultSchema = z.object({
  value_bool: z.boolean(),
});

export type ItemResultInput = z.infer<typeof itemResultSchema>;
