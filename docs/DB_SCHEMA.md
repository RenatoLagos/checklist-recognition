# Daymark Database Schema

## Overview

This document describes the canonical persistence substrate for Daymark
(Milestone 1). The schema lives in Postgres 16, is owned by the
`daymark` role, and is evolved exclusively through Alembic migrations —
declarative SQLAlchemy 2 models in `apps/api/daymark_api/models/` are a
query-time convenience, NOT a source of truth. `Base.metadata.create_all()`
is never called outside Alembic's autogenerate diffing.

> **Checkbox-only invariant (post-M7 polish, ADR-039 promoted):**
> migration `0006_drop_text_number` is the forward-only step that
> committed Daymark to a single template-item kind — checkbox. The
> previously-polymorphic `template_items.type`,
> `item_results.value_text`, `item_results.value_number`, and the
> `ck_item_results_exactly_one_value` CHECK are gone; `value_bool` is
> NOT NULL. Forward auditors looking for the data-loss boundary should
> read `apps/api/alembic/versions/0006_drop_text_number.py` first.

Design invariants the rest of the app relies on:

- **UUID v7 primary keys**, generated application-side via
  `uuid_utils.uuid7()` (see the `UUIDPrimaryKey` mixin in
  `apps/api/daymark_api/core/base.py`). There is no `server_default` for
  `id` — every INSERT carries the value, so callers never need
  `RETURNING id` just to learn what they already know.
- **JSONB for evolving blobs** — `templates.layout_config`,
  `template_items.roi_config`, `page_instances.qr_payload`,
  `scans.raw_cv`, `scans.raw_ocr`, `audit_logs.payload`. Everything
  that would otherwise trigger a migration every time the UI grows a
  knob lives in JSONB.
- **Eight tables, one trigger, one function**. Seven of the eight tables
  are append-only (`CreatedAtMixin`); only `templates` carries
  `updated_at` (`TimestampMixin`) and therefore owns the one trigger.
- **CHECK constraints over PG ENUMs** for enum-like strings
  (`challenges.status`, `scans.processing_status`,
  `item_results.source`) — adding a value is a plain `ALTER TABLE`
  instead of the `ALTER TYPE ... ADD VALUE` ceremony. (`template_items.type`
  used to live in this list pre-0006; it has been removed entirely.)

---

## Tables

### `users`

Single-user v1, multi-user-ready shape. Every other table carries a
`user_id` FK so later work only needs to drop the "one row" invariant.
Append-only (`CreatedAtMixin`).

| Column        | Type                     | Nullable | Notes                                |
|---------------|--------------------------|----------|--------------------------------------|
| `id`          | `UUID`                   | NOT NULL | PK (`pk_users`); UUIDv7 from app.    |
| `email`       | `VARCHAR(320)`           | NOT NULL | UNIQUE (`uq_users_email`); seed key. |
| `display_name`| `VARCHAR(255)`           | NOT NULL | Rendered in printed page headers.    |
| `created_at`  | `TIMESTAMPTZ`            | NOT NULL | `DEFAULT now()`.                     |

**Indexes**: PK + unique on `email` (implicit index).

**FKs**: none (root of the graph).

### `templates`

Reusable page layout definition. Carries `updated_at` and is the single
table with a trigger.

| Column         | Type           | Nullable | Notes                                    |
|----------------|----------------|----------|------------------------------------------|
| `id`           | `UUID`         | NOT NULL | PK (`pk_templates`); UUIDv7 from app.    |
| `user_id`      | `UUID`         | NOT NULL | FK → `users.id` **ON DELETE RESTRICT**.  |
| `name`         | `VARCHAR(255)` | NOT NULL | Internal identifier.                     |
| `title`        | `VARCHAR(255)` | NOT NULL | Printed at the top of every page.        |
| `subtitle`     | `VARCHAR(255)` | NULL     | Optional second line.                    |
| `paper_size`   | `VARCHAR(32)`  | NOT NULL | `DEFAULT 'A4'`.                          |
| `language`     | `VARCHAR(16)`  | NOT NULL | `DEFAULT 'es'`.                          |
| `version`      | `INTEGER`      | NOT NULL | `DEFAULT 1`; bumped on layout break.     |
| `layout_config`| `JSONB`        | NOT NULL | `DEFAULT '{}'::jsonb`; renderer config.  |
| `is_active`    | `BOOLEAN`      | NOT NULL | `DEFAULT true`; soft-delete flag.        |
| `created_at`   | `TIMESTAMPTZ`  | NOT NULL | `DEFAULT now()`.                         |
| `updated_at`   | `TIMESTAMPTZ`  | NOT NULL | `DEFAULT now()`; maintained by trigger.  |

**Indexes**: PK only.

**FKs**:

- `fk_templates_user_id_users` → `users(id)` **ON DELETE RESTRICT**

### `template_items`

A single checkbox cell on a template's printable layout. Append-only
(`CreatedAtMixin`). The `type` column was dropped in migration 0006
(checkbox-only invariant); historical schemas had a `VARCHAR(32) NOT
NULL` `type` field with a `ck_template_items_type` CHECK.

| Column          | Type            | Nullable | Notes                                                       |
|-----------------|-----------------|----------|-------------------------------------------------------------|
| `id`            | `UUID`          | NOT NULL | PK (`pk_template_items`); UUIDv7 from app.                  |
| `template_id`   | `UUID`          | NOT NULL | FK → `templates.id` **ON DELETE CASCADE**.                  |
| `label`         | `VARCHAR(255)`  | NOT NULL | Printed next to the cell.                                   |
| `description`   | `VARCHAR(1024)` | NULL     | Optional long form.                                         |
| `position_index`| `INTEGER`       | NOT NULL | Rendering order, per-template (not globally unique).        |
| `roi_config`    | `JSONB`         | NOT NULL | `DEFAULT '{}'::jsonb`; CV region-of-interest hints.         |
| `is_required`   | `BOOLEAN`       | NOT NULL | `DEFAULT false`; reserved for future validation.            |
| `is_active`     | `BOOLEAN`       | NOT NULL | `DEFAULT true`; soft-delete flag.                           |
| `created_at`    | `TIMESTAMPTZ`   | NOT NULL | `DEFAULT now()`.                                            |

**Indexes**:

- `ix_template_items_tpl_pos` on `(template_id, position_index)` — hot
  path is "items for template X in render order".

**FKs**:

- `fk_template_items_template_id_templates` → `templates(id)` **ON DELETE CASCADE**

### `challenges`

A time-bounded habit streak. Append-only (`CreatedAtMixin`); the
end-state is terminal (no resume from `abandoned`, a new challenge is
created instead).

| Column        | Type            | Nullable | Notes                                                      |
|---------------|-----------------|----------|------------------------------------------------------------|
| `id`          | `UUID`          | NOT NULL | PK (`pk_challenges`); UUIDv7 from app.                     |
| `user_id`     | `UUID`          | NOT NULL | FK → `users.id` **ON DELETE RESTRICT**.                    |
| `name`        | `VARCHAR(255)`  | NOT NULL | e.g. `"Agua 30 días"`.                                     |
| `description` | `VARCHAR(1024)` | NULL     | Optional dashboard detail.                                 |
| `total_days`  | `INTEGER`       | NOT NULL | Target length.                                             |
| `start_date`  | `DATE`          | NOT NULL | Day-of-year start.                                         |
| `end_date`    | `DATE`          | NULL     | Set when `status` moves out of `active`.                   |
| `status`      | `VARCHAR(32)`   | NOT NULL | `DEFAULT 'active'`; CHECK (`ck_challenges_status`): `active / completed / abandoned`. |
| `created_at`  | `TIMESTAMPTZ`   | NOT NULL | `DEFAULT now()`.                                           |

**Indexes**: PK only.

**FKs**:

- `fk_challenges_user_id_users` → `users(id)` **ON DELETE RESTRICT**

### `page_instances`

A rendered, dated, printable page. Append-only (`CreatedAtMixin`). The
row is written once at render time; scans and item_results attach to it,
but the page itself never mutates.

| Column             | Type            | Nullable | Notes                                                          |
|--------------------|-----------------|----------|----------------------------------------------------------------|
| `id`               | `UUID`          | NOT NULL | PK (`pk_page_instances`); UUIDv7 from app.                     |
| `template_id`      | `UUID`          | NOT NULL | FK → `templates.id` **ON DELETE RESTRICT**.                    |
| `template_version` | `INTEGER`       | NOT NULL | Snapshot of `templates.version` at render. See Versioning.     |
| `challenge_id`     | `UUID`          | NULL     | FK → `challenges.id` **ON DELETE RESTRICT**.                   |
| `challenge_day`    | `INTEGER`       | NULL     | 1-based day within the challenge.                              |
| `challenge_total`  | `INTEGER`       | NULL     | Challenge length at render (denormalized for no-JOIN renders). |
| `display_date`     | `VARCHAR(128)`  | NOT NULL | Verbatim rendered string (e.g. `"Lunes 04 de Abril"`).         |
| `iso_date`         | `DATE`          | NOT NULL | Machine-indexable date (for range queries).                    |
| `qr_payload`       | `JSONB`         | NULL     | Populated on render; schema v1 = `{v, pid, cd}`.               |
| `pdf_file_path`    | `VARCHAR(512)`  | NOT NULL | Local disk in v1; object-storage path later.                   |
| `created_at`       | `TIMESTAMPTZ`   | NOT NULL | `DEFAULT now()`.                                               |

**Indexes**:

- `ix_page_instances_iso_date` on `(iso_date)` — hot path is "pages
  between X and Y".

**FKs**:

- `fk_page_instances_template_id_templates` → `templates(id)` **ON DELETE RESTRICT**
- `fk_page_instances_challenge_id_challenges` → `challenges(id)` **ON DELETE RESTRICT**

### `scans`

One photograph of a printed page and the pipeline state around it.
Append-only (`CreatedAtMixin`); `processing_status` is the only
meaningful state machine and `processed_at` tracks its exit, not
`updated_at`.

| Column              | Type            | Nullable | Notes                                                                   |
|---------------------|-----------------|----------|-------------------------------------------------------------------------|
| `id`                | `UUID`          | NOT NULL | PK (`pk_scans`); UUIDv7 from app.                                       |
| `page_instance_id`  | `UUID`          | NOT NULL | FK → `page_instances.id` **ON DELETE RESTRICT**.                        |
| `image_path`        | `VARCHAR(512)`  | NOT NULL | Uploaded image location (local v1).                                     |
| `processing_status` | `VARCHAR(32)`   | NOT NULL | `DEFAULT 'pending'`; CHECK (`ck_scans_processing_status`): `pending / processing / completed / failed / needs_review`. |
| `raw_cv`            | `JSONB`         | NULL     | CV worker output (boxes, confidences).                                  |
| `raw_ocr`           | `JSONB`         | NULL     | OCR worker output.                                                      |
| `error`             | `VARCHAR(2048)` | NULL     | Human-readable failure detail.                                          |
| `processed_at`      | `TIMESTAMPTZ`   | NULL     | Exit timestamp from `processing`.                                       |
| `created_at`        | `TIMESTAMPTZ`   | NOT NULL | `DEFAULT now()`.                                                        |

**Indexes**: PK only.

**FKs**:

- `fk_scans_page_instance_id_page_instances` → `page_instances(id)` **ON DELETE RESTRICT**

### `item_results`

The final value for one template item on one page instance — a
**decision**, not a history of attempts (the history lives in `scans`).
Exactly one result per `(page_instance, template_item)`. Migration 0006
dropped `value_text` / `value_number` and the
`ck_item_results_exactly_one_value` CHECK; `value_bool` is now NOT NULL.

| Column                | Type            | Nullable | Notes                                                                  |
|-----------------------|-----------------|----------|------------------------------------------------------------------------|
| `id`                  | `UUID`          | NOT NULL | PK (`pk_item_results`); UUIDv7 from app.                               |
| `page_instance_id`    | `UUID`          | NOT NULL | FK → `page_instances.id` **ON DELETE CASCADE** (M4 / 0002).            |
| `template_item_id`    | `UUID`          | NOT NULL | FK → `template_items.id` **ON DELETE RESTRICT**.                       |
| `scan_id`             | `UUID`          | NULL     | FK → `scans.id` **ON DELETE SET NULL** (manual entries have no scan).  |
| `value_bool`          | `BOOLEAN`       | NOT NULL | The checkbox value. NOT NULL after 0006.                               |
| `confidence`          | `NUMERIC`       | NULL     | Worker confidence 0.0 — 1.0; NULL for `manual`.                        |
| `source`              | `VARCHAR(16)`   | NOT NULL | CHECK (`ck_item_results_source`): `cv / ocr / manual`.                 |
| `corrected_manually`  | `BOOLEAN`       | NOT NULL | `DEFAULT false`; orthogonal to `source` — see Learned below.           |
| `created_at`          | `TIMESTAMPTZ`   | NOT NULL | `DEFAULT now()`.                                                       |

**Uniqueness**:

- `uq_item_results_page_item` on `(page_instance_id, template_item_id)`
  — one decision per (page, item).

**Indexes**: PK + the unique tuple above (implicit index).

**FKs**:

- `fk_item_results_page_instance_id_page_instances` → `page_instances(id)` **ON DELETE RESTRICT**
- `fk_item_results_template_item_id_template_items` → `template_items(id)` **ON DELETE RESTRICT**
- `fk_item_results_scan_id_scans` → `scans(id)` **ON DELETE SET NULL**

> **Learned**: `source='cv'` + `corrected_manually=true` means the CV
> pipeline produced the value and a human later overrode it. Analytics
> can distinguish "CV nailed it" from "we caught a CV miss" without
> losing either signal.

### `audit_logs`

Append-only action trail. Intentionally has **no ORM back-references**
on User / Template / etc. so lazy loads never accidentally full-scan
this high-volume table.

| Column         | Type          | Nullable | Notes                                                                       |
|----------------|---------------|----------|-----------------------------------------------------------------------------|
| `id`           | `UUID`        | NOT NULL | PK (`pk_audit_logs`); UUIDv7 from app.                                      |
| `user_id`      | `UUID`        | NULL     | FK → `users.id` **ON DELETE SET NULL** (audit survives user deletion).      |
| `entity_type`  | `VARCHAR(64)` | NOT NULL | Soft-FK discriminator (e.g. `template`, `page_instance`, `scan`).           |
| `entity_id`    | `UUID`        | NOT NULL | Soft-FK target — plain `UUID`, NOT a database FK (must survive deletions).  |
| `action`       | `VARCHAR(64)` | NOT NULL | Free-form verb (`create`, `update`, `delete`, `upload_scan`, …).            |
| `payload`      | `JSONB`       | NULL     | Action-specific detail (before/after diffs, request context).               |
| `created_at`   | `TIMESTAMPTZ` | NOT NULL | `DEFAULT now()`.                                                            |

**Indexes**: PK only.

**FKs**:

- `fk_audit_logs_user_id_users` → `users(id)` **ON DELETE SET NULL**

> **Learned**: `entity_type` + `entity_id` is a *soft* FK by design. If
> the referenced row is later deleted, the audit row stays. That's the
> whole point — an audit you can erase is not an audit.

---

## Relationships Diagram

```
                                 +-------+
                                 | users |
                                 +---+---+
                              1    |      1
           +--------------------+  |  +--------------------+
           |                    |  |  |                    |
           v RESTRICT           v  v RESTRICT              v SET NULL
   +-------+--------+        +-+--+-------+         +------+-----+
   |   templates    |        | challenges |         | audit_logs |
   +-------+--------+        +------+-----+         +------------+
     1 |         1 |            1   |               (soft FK:
 CASC  |  RESTRICT |       RESTRICT |                entity_type
       v           v                v                / entity_id)
+------+-------+   +----------------+-------+
|template_items|   |    page_instances      |
+------+-------+   +------+-----------+-----+
       |              1   |           |   1
       | RESTRICT         |           |
       |                  | RESTRICT  | RESTRICT
       v                  v           v
+------+------+     +-----+-----+
| item_results|<--- |   scans   |
+-------------+ SET +-----------+
                NULL
```

- `templates -> template_items` is **CASCADE** — items have no meaning
  without their parent template.
- Every other parent relationship is **RESTRICT** — removing history
  (templates that rendered pages, users that own templates, scans that
  feed results) is a deliberate operator action, not an accidental
  cascade.
- `item_results.scan_id` is **SET NULL** — a manual-entry row is valid
  with no scan, and a purged scan shouldn't destroy the decision it
  produced.
- `audit_logs.user_id` is **SET NULL** — the audit must outlive the
  user it mentions.

---

## Constraints Recap

Named constraints (search by name if the app surfaces `IntegrityError`):

**Primary keys**

- `pk_users`, `pk_templates`, `pk_template_items`, `pk_challenges`,
  `pk_page_instances`, `pk_scans`, `pk_item_results`, `pk_audit_logs`

**Unique constraints**

- `uq_users_email` on `users(email)`
- `uq_item_results_page_item` on `item_results(page_instance_id, template_item_id)`

**Check constraints**

- `ck_challenges_status` — `status IN ('active', 'completed', 'abandoned')`
- `ck_scans_processing_status` — `processing_status IN ('pending', 'processing', 'completed', 'failed', 'needs_review')`
- `ck_item_results_source` — `source IN ('cv', 'ocr', 'manual')`

> Removed in migration 0006: `ck_template_items_type`,
> `ck_item_results_exactly_one_value`. See the checkbox-only invariant
> note at the top of this document.

**Foreign keys**

- `fk_templates_user_id_users` — RESTRICT
- `fk_template_items_template_id_templates` — CASCADE
- `fk_challenges_user_id_users` — RESTRICT
- `fk_page_instances_template_id_templates` — RESTRICT
- `fk_page_instances_challenge_id_challenges` — RESTRICT
- `fk_scans_page_instance_id_page_instances` — RESTRICT
- `fk_item_results_page_instance_id_page_instances` — CASCADE (M4 / 0002)
- `fk_item_results_template_item_id_template_items` — RESTRICT
- `fk_item_results_scan_id_scans` — SET NULL
- `fk_audit_logs_user_id_users` — SET NULL

**Indexes (explicit, beyond PK/UNIQUE)**

- `ix_template_items_tpl_pos` on `template_items(template_id, position_index)`
- `ix_page_instances_iso_date` on `page_instances(iso_date)`

---

## Triggers

### `touch_updated_at()` + `trg_templates_touch_updated_at`

The `templates` table is the only one with `updated_at`
(`TimestampMixin`). Keeping `updated_at` correct in the DB (not in the
ORM) means raw SQL, Alembic data migrations, and future background
jobs all write consistent timestamps without remembering to set the
column themselves.

```sql
CREATE OR REPLACE FUNCTION touch_updated_at() RETURNS TRIGGER AS $$
BEGIN
    NEW.updated_at = now();
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER trg_templates_touch_updated_at
BEFORE UPDATE ON templates
FOR EACH ROW EXECUTE FUNCTION touch_updated_at();
```

Both are created in `alembic/versions/0001_initial.py`. If a future
table adopts `TimestampMixin`, its migration MUST add an analogous
`CREATE TRIGGER` — there is no global DDL trigger that auto-attaches.

---

## Versioning Notes

- **Item-type catalog (post-M7).** v1 supports only boolean (checkbox)
  template items per ADR-039 (promoted from "scope deferral" to
  permanent product call by migration 0006). Any future second item
  type would land as a fresh column + migration; we do not plan to
  resurrect the polymorphic shape that 0006 destroyed.
- **`templates.version`** — application-level integer, bumped whenever
  a breaking layout change ships. The migration sets `DEFAULT 1`.
  The bump is an application-level decision; the DB does not enforce
  monotonicity.
- **`page_instances.template_version`** — a **snapshot**, written once
  at render time, and treated by the application as **immutable after
  INSERT**. It must never be mutated post-insert. Any code path that
  needs to "fix" an historical page must instead render a new page and
  insert a new row, and (per design) write to `audit_logs` explaining
  why. The DB does not enforce immutability here — it's a contract
  upheld by the domain layer.

  **Reproducibility caveat (M5 honesty update)**: pages render from the
  **current** `template_items` at render time. The `template_version`
  column pins the template's version-at-creation as a label, but true
  byte-for-byte reproducibility of a historical PDF would require a
  `template_items` version history (snapshot of every item row as it
  existed at render time). That history is **deferred debt** — post-v1
  schema work. Until it lands, re-rendering an old page after the
  template has been edited **will** produce different output, even
  though `template_version` is unchanged.

---

## Migrations Workflow

Alembic is wired to the same async settings loader as the app
(`alembic/env.py` → `daymark_api.core.config.get_settings()`) so the
DSN has a single source of truth.

- `make db-migrate` — `alembic upgrade head` inside the `api` container.
- `make db-revision MSG="short description"` — create a new revision
  (`{rev}_{slug}.py` under `apps/api/alembic/versions/`).
- `make db-downgrade` — roll the DB back exactly one revision.
- `make db-reset` — destructive: wipes the volume and re-applies all
  revisions from scratch.

Reversibility is guarded by a dedicated test
(`apps/api/tests/test_migrations_reversible.py`) that applies
`upgrade head`, then `downgrade base`, then `upgrade head` again on a
disposable DB (ADR-008) and asserts the tables round-trip cleanly.

---

## Seed

The FastAPI lifespan runs a single-user seed on every boot:
`INSERT INTO users (id, email, display_name, created_at) VALUES (...)
ON CONFLICT (email) DO NOTHING`. The email comes from the
`DAYMARK_USER_EMAIL` env var (set in `.env` / docker-compose), which is
also the canonical identity every other `user_id` FK points at in v1.
The seed is idempotent, runs in its own transaction, and never touches
rows it didn't create.
