# GroceryPilot Staging Cutover Runbook

**Scope:** rehearse and validate the SQLite-to-PostgreSQL cutover for GroceryPilot on a
disposable or staging target. This runbook does not authorize a production migration by
itself. Production remains read-only until the operator, release owner, and data owner
explicitly sign off on the staging results.

**Non-goals:** no production database is contacted or modified by the preparation steps,
no automatic deletion of QA records, and no silent repair of inventory data. Every write is
explicitly flagged and confirmed.

> **Migration reference warning:** this runbook was written against an earlier migration
> sequence. The active repository migration graph is `0001_initial`,
> `0002_bootstrap_main_location`, and `0003_customer_commerce`; files
> `0007_location_one_default` and `0009_customeraddress_details_and_default` are archived
> under `backend/apps/core/old_migrations/` and are not active migrations. Do not run the
> runbook's `migrate core 0007`, `sqlmigrate core 0009`, or `0007`/`0009` verification
> commands against this repository. Reconcile this runbook with the active graph and
> confirm the target database state read-only before executing any migration step.

**Read-only readiness command:** `manage.py verify_cutover_readiness` checks configuration,
Django system checks, migration state, location/inventory integrity, and `STATIC_ROOT`.
It never writes to SQLite, PostgreSQL, the filesystem, or the environment. It exits
non-zero when blockers exist and supports `--json`.

### Production release preflight (read-only)

Before any staging or production deployment, run the narrower release gate against the intended
disposable/staging database:

```bash
DJANGO_DEBUG=false \
DATABASE_ENGINE=postgres \
DATABASE_NAME='...' DATABASE_USER='...' DATABASE_PASSWORD='...' \
DATABASE_HOST='...' DATABASE_PORT='5432' \
"$PY" manage.py production_release_preflight --json
```

The command never prints credential values, repairs records, applies migrations, creates files,
or changes environment variables. It exits non-zero and reports operator actions when debug mode
is enabled, the database is not PostgreSQL, required `DATABASE_*` configuration is absent, the
database does not contain exactly one default `Location`, or migrations are pending. Duplicate
locations are reported by safe id/code identifiers only.

A passing preflight is not production authorization. The release owner and data owner must still
approve the staging rehearsal, verified backup/restore path, and any legacy-location repair.
Never run a repair command from this preflight; follow the approved backup, dry-run, and explicit
confirmation steps below only after resolving the reported conflict.

### CustomerAddress migration 0009 compatibility gate

Migration `core.0009_customeraddress_details_and_default` must be treated as **deployment-state
unknown** until an authorized DBA checks each shared/staging environment. Repository files and
local listener discovery do not prove whether a shared database has applied a migration. Do not
rewrite migration 0009 while that status is unknown or if it may already be applied.

Use a read-only query against the confirmed target only; never infer the result from the code:

```bash
PGPASSWORD="${DATABASE_PASSWORD-}" psql \
  -h "$DATABASE_HOST" -p "$DATABASE_PORT" -U "$DATABASE_USER" -d "$DATABASE_NAME" \
  -X -v ON_ERROR_STOP=1 -P pager=off \
  -c "SELECT app, name, applied FROM django_migrations WHERE app='core' AND name='0009_customeraddress_details_and_default';"
```

This command is permitted only after the operator confirms that the target is the intended
disposable/staging database. It must not be run against an unverified local PostgreSQL listener.

#### If 0009 is recorded as applied

- Preserve the migration file and migration history permanently.
- Verify the `phone`, `recipient_name`, and `state` columns and the one-default-address partial
  uniqueness index exist.
- Run the duplicate-default and required-field audits below.
- Backfill only from approved real customer data; never invent placeholder values.
- Enforce non-null values in a separately reviewed migration after the backfill passes.

#### If 0009 is not recorded and the table is non-empty

Installed Django 5.2.5 computes an effective empty-string default for each of these
`blank=True`, `null=False`, no-declared-default `CharField`s. PostgreSQL `sqlmigrate` is expected
to add each column with `DEFAULT '' NOT NULL`, then remove the database default. This is
schema-executable for existing rows, but it is **not** an approved business-data backfill:
empty strings may fail required-field or customer-data quality policy.

Before running `migrate`, obtain DBA and data-owner approval for the effective empty-string
backfill, or use a separately reviewed phased migration that adds nullable columns and backfills
approved real data before enforcing `NOT NULL`:

1. Take and verify a PostgreSQL backup.
2. Confirm duplicate default audits return zero rows.
3. Choose either the reviewed 0009 execution with explicit approval for empty-string values, or a
   forward-compatible nullable-column/backfill procedure using approved real data.
4. Confirm no required field remains null or blank if the data policy requires populated values.
5. Confirm duplicate-default audits return zero rows before the partial unique index is created.
6. Reconcile the resulting schema with Django’s migration state; do not casually use `--fake`.
7. Enforce `NOT NULL` only after the approved backfill gate passes.

The exact PostgreSQL SQL and migration-state recording method must be reviewed by the DBA against
`manage.py sqlmigrate core 0009` using the PostgreSQL backend; this runbook does not authorize
execution.

#### Read-only CustomerAddress gates

Migration record status:

```sql
SELECT app, name, applied
FROM django_migrations
WHERE app = 'core'
  AND name = '0009_customeraddress_details_and_default';
```

Current address row count:

```sql
SELECT COUNT(*) AS customer_address_count
FROM core_customeraddress;
```

Nullability of the 0009 columns:

```sql
SELECT column_name, data_type, is_nullable
FROM information_schema.columns
WHERE table_schema = current_schema()
  AND table_name = 'core_customeraddress'
  AND column_name IN ('phone', 'recipient_name', 'state')
ORDER BY column_name;
```

For Plan A, the expected pre-enforcement result is `YES` for all three columns. Do not approve
the later enforcement migration until the approved real-data backfill is complete and the result
is `NO` for all three columns.

Duplicate defaults:

```sql
SELECT customer_id,
       ARRAY_AGG(id ORDER BY id) AS default_address_ids,
       ARRAY_AGG(label ORDER BY id) AS default_address_labels,
       COUNT(*) AS default_count
FROM core_customeraddress
WHERE is_default IS TRUE
GROUP BY customer_id
HAVING COUNT(*) > 1
ORDER BY customer_id;
```

Required-field backfill status after the nullable columns exist:

```sql
SELECT COUNT(*) AS incomplete_addresses
FROM core_customeraddress
WHERE phone IS NULL OR btrim(phone) = ''
   OR recipient_name IS NULL OR btrim(recipient_name) = ''
   OR state IS NULL OR btrim(state) = '';
```

The duplicate query and incomplete-address query must both return zero rows before enforcing
non-null fields or approving the migration for release.

---

## 1. Roles and preconditions

| Item | Required value |
| --- | --- |
| Release owner | ______________________________ |
| Data owner | ______________________________ |
| Operator | ______________________________ |
| Maintenance window start/end | ______________________________ |
| Staging target host/database | ______________________________ |
| Backup retention owner | ______________________________ |

Before starting:

- [ ] The application is in a maintenance window and application writes are stopped.
- [ ] No background worker, scheduler, or second app instance is writing to SQLite.
- [ ] The staging PostgreSQL target is disposable or has a verified restore path.
- [ ] The production database has **not** been pointed at any command in this runbook.
- [ ] The operator has read Section 11 (rollback points) before running a write command.
- [ ] Disk space is sufficient for SQLite, export JSON, and PostgreSQL backups.

Set shell variables once per terminal:

```bash
export REPO="/home/cis/practice/grossaryapp"
export BACKEND="$REPO/backend"
export PY="$REPO/.venv/bin/python"   # Python 3.10+ with backend requirements installed
export SOURCE_DB="$BACKEND/db.sqlite3"
export BACKUP_DIR="$BACKEND/migration_backups"
export TS="$(date -u +%Y%m%dT%H%M%SZ)"
cd "$BACKEND"
mkdir -p "$BACKUP_DIR"
```

Confirm the interpreter and Django version:

```bash
"$PY" -c 'import django; print(django.get_version())'
"$PY" manage.py check
```

Expected: Django 5.x and `System check identified no issues`.

---

## 2. Optional: clean up the manually created local QA customer/orders

Only do this if the QA records must not be migrated. **Cleanup requires a passing
`audit_qa_records` audit and an operator-approved reconciliation plan. No cleanup may be
approved without both.**

The approved path is `cleanup_qa_reconcile`. It is deliberately narrow:

- It defaults to dry-run and is restricted to SQLite.
- It requires the exact customer username, **every** order id, **every** expected movement id,
  and exact product/location/balance/`Product.stock` before-and-after values.
- It refuses to run without a passing `audit_qa_records` result, blockers, or an incomplete
  order set.
- Writes require `--write`, `--confirm-reconciliation`, and a non-empty
  `--approval-reference`.
- It creates a verified backup, SHA-256 checksum, and immutable plan report before any write.
- In one transaction it restores `InventoryBalance` and default-location `Product.stock`, then
  deletes only the approved stock movements, order items, orders, addresses, and customer.
- It retains the linked Django login user unless `--delete-user --confirm-delete-user` is
  explicitly supplied through the separate confirmation path.
- It never silently deletes sales, payments, returns, held sales, audit logs, or idempotency
  collisions; unsupported relationships abort the run.
- It verifies post-write balances, product stock, and global integrity, and rolls back
  completely on any mismatch.

The older `cleanup_qa_records` command remains available for legacy inspection, but it is **not
approved** for this plan because it neither restores stock nor deletes `StockMovement` rows.

Known local QA records (verify before using):

| Item | Value |
| --- | --- |
| Customer | `QA Shopper`, mobile `9876501234`, database id `106` |
| Order 1 | `WEB-120903838298` |
| Order 2 | `WEB-120920711411` |
| Linked login user | `qa_store_20261211`, database id `5` (retained by cleanup) |
| Product | `Bananas 1kg`, database id `187`, deducted `30 -> 29 -> 28` |

### 2.1 Audit the exact records first (mandatory, read-only)

`audit_qa_records` is read-only. It does not delete, update, restore stock, migrate, or write
anything. It reports every related order, item, sale, payment, return, stock movement, audit log,
and idempotency record, plus a proposed (not executed) stock-restoration plan.

```bash
"$PY" manage.py audit_qa_records \
  --customer-username qa_store_20261211 \
  --order-id 4 \
  --order-id 5
```

Or, with machine-readable output for the evidence bundle:

```bash
"$PY" manage.py audit_qa_records \
  --customer-username qa_store_20261211 \
  --order-id 4 \
  --order-id 5 \
  --json > "$BACKUP_DIR/qa-audit.json"
```

Expected:
- Human output begins with `QA audit: SAFE TO APPROVE WITH PLAN`.
- `Read-only: True` is shown.
- `STOCK RESTORATION PLAN (NOT EXECUTED)` shows the balance and `Product.stock` before/after.
- `BLOCKING RISKS` is empty.
- The command exits `0` only when `safe_to_delete` is true. Any blocking risk exits non-zero.

**Cleanup gate:** stop unless the audit exits `0` and the operator records the audit output
and the reconciliation plan in the change/approval record. Do not proceed on warnings alone;
review each warning, especially:

- `cleanup.tooling_gap` — the cleanup command will not restore stock or remove movements.
- `user.orphaned_by_cleanup` — the login user is retained and must be reviewed separately.
- `idempotency.released` — a retry with the same key can create a new order after cleanup.
- `integrity.global` — global location/stock issues must be covered by the approved plan.

### 2.2 Legacy preview of the records (optional, still no writes)

The approved path is `cleanup_qa_reconcile` in Section 2.3. The older
`cleanup_qa_records --dry-run` may still be used as an additional read-only preview. It never
restores stock and must not be used to apply the reconciliation.

```bash
"$PY" manage.py cleanup_qa_records \
  --customer-mobile 9876501234 \
  --order-number WEB-120903838298 \
  --order-number WEB-120920711411 \
  --backup-dir "$BACKUP_DIR" \
  --dry-run
```

Expected:
- Output shows the backup path, checksum, and audit report path.
- Output ends with `DRY RUN: no QA customer or order records were deleted.`
- The audit JSON records the customer, both orders, item counts, and related-record counts.

Review the audit JSON before continuing:

```bash
"$PY" - <<'PY'
import glob, json
path = sorted(glob.glob('migration_backups/qa-cleanup-*.json'))[-1]
data = json.load(open(path))
print(path)
print(json.dumps(data['criteria'], indent=2))
print(json.dumps(data['orders'], indent=2))
print(json.dumps(data['related'], indent=2))
print(json.dumps(data['linked_user'], indent=2))
PY
```

Stop if any order is missing, if `related.sales` or `related.held_sales` is non-zero, or if
the linked user is unexpected. The command refuses those cases, but the operator must still
review the evidence.

### 2.3 Apply the atomic cleanup and stock reconciliation (only after approval)

Before this step, the approval record must contain:

- [ ] The exact `audit_qa_records` command and its `0` exit status.
- [ ] A complete explicit order id set; no customer order may be omitted.
- [ ] Every `StockMovement` id that will be deleted.
- [ ] The approved product/location/balance/`Product.stock` before-and-after values.
- [ ] The operator's change/approval reference and a named approver.
- [ ] Confirmation that no sale/payment/return/held-sale/audit-log/idempotency blocker remains.
- [ ] A write freeze and a verified backup destination.
- [ ] The rollback owner and restore procedure.

The `--expect` format is:

```text
product_id,location_id,balance_before,balance_after,product_stock_before,product_stock_after,movement_ids
```

Separate multiple movement ids with `|`. Repeat `--expect` once per product/location group.
The values must match the current database exactly; any drift is a stale-stock refusal.

For the known QA records, the approved expectations are one group:

```text
187,1,28,30,28,30,44|45
```

First run the mandatory dry-run. It validates the audit gate, the complete order set, every
movement chain, and every expected quantity, and writes an immutable plan report. It does not
create a backup and changes no database rows:

```bash
"$PY" manage.py cleanup_qa_reconcile \
  --customer-username qa_store_20261211 \
  --order-id 4 \
  --order-id 5 \
  --movement-id 44 \
  --movement-id 45 \
  --expect '187,1,28,30,28,30,44|45' \
  --approval-reference "$APPROVAL_REFERENCE" \
  --backup-dir "$BACKUP_DIR/qa-reconcile" \
  --report-dir "$BACKUP_DIR/qa-reconcile-reports" \
  --dry-run
```

Expected:
- `QA reconciliation: DRY RUN VALIDATED`
- `Audit gate: safe_to_delete=True blockers=0`
- The plan report path and SHA-256 are printed with mode `0o444`.
- No backup directory is created and no records change.

Only after the dry-run is reviewed and approved, run the write:

```bash
"$PY" manage.py cleanup_qa_reconcile \
  --customer-username qa_store_20261211 \
  --order-id 4 \
  --order-id 5 \
  --movement-id 44 \
  --movement-id 45 \
  --expect '187,1,28,30,28,30,44|45' \
  --approval-reference "$APPROVAL_REFERENCE" \
  --backup-dir "$BACKUP_DIR/qa-reconcile" \
  --report-dir "$BACKUP_DIR/qa-reconcile-reports" \
  --write --confirm-reconciliation
```

The command refuses if any of these are true:

- `audit_qa_records` has a blocking risk, or the selected order set is incomplete.
- A supplied order, item, movement, product, location, balance, or expected value no longer
  matches the database exactly.
- A sale, payment, return, held sale, audit log, idempotency collision, or other unsupported
  relationship references a record that would be deleted.
- `--write` is supplied without `--confirm-reconciliation`, `--approval-reference`, or a
  verified backup/checksum.

Expected write output:
- `QA reconciliation: APPLIED`
- A verified backup, checksum, immutable plan report, and immutable result report.
- `DELETED RECORDS` shows exactly the approved movements, order items, orders, addresses, and
  customer; `users` is `0` unless the separate deletion path was approved.
- `STOCK RESTORED` shows balance `28 -> 30` and `Product.stock 28 -> 30` for product `187`.
- `POST-WRITE GLOBAL INTEGRITY` shows no regression from the pre-write baseline.
- `POST-WRITE VERIFICATION` shows every check `True`.

If any mismatch, database error, or verification failure occurs, the transaction rolls back
completely and a failure report is written. Do not retry with edited expectations; rerun the
audit first.

### 2.4 Post-reconciliation verification gate

Run these read-only checks after a successful write:

```bash
"$PY" manage.py diagnose_location_integrity
"$PY" manage.py verify_cutover_readiness
"$PY" manage.py shell -c "
from apps.core.models import Order, Customer, StockMovement
print('orders', Order.objects.filter(pk__in=[4,5]).count())
print('customers', Customer.objects.filter(pk=106).count())
print('movements', StockMovement.objects.filter(pk__in=[44,45]).count())
"
```

Expected:
- Product `187` has `Product.stock == 30` and its `MAIN` balance is `30`.
- Orders `4`/`5`, customer `106`, and movements `44`/`45` are absent.
- The login user `qa_store_20261211` is still present unless explicitly deleted.
- No new global integrity blocker appears compared with the pre-write baseline.

### 2.5 Rollback after a committed reconciliation

The command is atomic, so a failed run needs no manual rollback. If a *committed* run must be
undone:

1. Stop writes/front-end traffic.
2. Preserve the immutable plan, result/failure reports, and checksums.
3. Restore the verified pre-write backup recorded in the result report.
4. Run `PRAGMA integrity_check`, `diagnose_location_integrity`, and `verify_cutover_readiness`.
5. Re-run `audit_qa_records` before attempting any new reconciliation.

Do not reconstruct deleted QA records with ad-hoc ORM writes.

If cleanup is not required, skip to Section 3. **Do not delete records with ad-hoc ORM
queries.**

---

## 3. Mandatory backups before any repair or migration

The repair and migration commands create their own backups, but the operator must also keep
an independent pre-change backup and verify it.

### 3.1 SQLite backup and integrity check

```bash
sqlite3 "$SOURCE_DB" ".backup '$BACKUP_DIR/sqlite-$TS.sqlite3'"
sha256sum "$BACKUP_DIR/sqlite-$TS.sqlite3" \
  | tee "$BACKUP_DIR/sqlite-$TS.sqlite3.sha256"
sqlite3 "$BACKUP_DIR/sqlite-$TS.sqlite3" 'PRAGMA integrity_check;'
```

Expected: `ok`.

Record the backup path and SHA-256 in the change ticket. Mark the backup read-only after
verification:

```bash
chmod 0444 "$BACKUP_DIR/sqlite-$TS.sqlite3" "$BACKUP_DIR/sqlite-$TS.sqlite3.sha256"
```

### 3.2 PostgreSQL backup (staging target, before import)

Use this before any confirmed import or re-import. For a Compose database:

```bash
docker compose exec -T db sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc' \
  > "$BACKUP_DIR/postgres-staging-before-import-$TS.dump"
pg_restore --list "$BACKUP_DIR/postgres-staging-before-import-$TS.dump" > /dev/null
sha256sum "$BACKUP_DIR/postgres-staging-before-import-$TS.dump" \
  | tee "$BACKUP_DIR/postgres-staging-before-import-$TS.dump.sha256"
```

For a direct PostgreSQL target:

```bash
pg_dump -h "$DATABASE_HOST" -p "$DATABASE_PORT" -U "$DATABASE_USER" \
  -Fc -d "$DATABASE_NAME" \
  > "$BACKUP_DIR/postgres-staging-before-import-$TS.dump"
pg_restore --list "$BACKUP_DIR/postgres-staging-before-import-$TS.dump" > /dev/null
sha256sum "$BACKUP_DIR/postgres-staging-before-import-$TS.dump" \
  | tee "$BACKUP_DIR/postgres-staging-before-import-$TS.dump.sha256"
```

Do not continue if either backup fails validation.

---

## 4. Diagnose the original SQLite database

```bash
"$PY" manage.py diagnose_location_integrity --json \
  > "$BACKUP_DIR/location-integrity-before-$TS.json"
echo "diagnose exit=$?"
```

The command exits non-zero when blockers exist. That is expected before repair. Inspect the
JSON:

```bash
"$PY" - <<'PY'
import glob, json
path = sorted(glob.glob('migration_backups/location-integrity-before-*.json'))[-1]
data = json.load(open(path))
print(path)
print('ok:', data['ok'])
print('defaults:', [x['code'] for x in data['default_locations']])
print('locations:', [(x['id'], x['code'], x['is_default']) for x in data['locations']])
print('blockers:')
for item in data['blocking_errors']:
    print(' -', item)
print('missing balances:', len(data['missing_balances']))
print('mismatches:', len(data['mismatches']))
PY
```

Current local state as of this runbook preparation (verified with the read-only diagnostic):

- Multiple defaults: `MAIN` (id `1`) and `DEMO-MAIN` (id `2`).
- `40` missing product balances at the secondary default (`DEMO-MAIN`).
- `1` `Product.stock` mismatch: Basmati Rice 5kg has `Product.stock=15.000` but a `MAIN`
  balance of `20.000`.
- Migration `core.0007_location_one_default` is **not applied**.
- `verify_cutover_readiness` exits non-zero with these blockers.

Do not run `migrate` while these blockers exist.

---

## 5. Dry-run the location repair with an operator-selected default

Choose the location that must become the single default. Use the JSON report; do not guess.
For the current local data, `MAIN` (id `1`) is the likely candidate because the missing
balances are at `DEMO-MAIN`, but the operator must confirm that `MAIN` has a balance for
every product.

Set the selected id:

```bash
export SELECTED_LOCATION_ID=1   # replace only after reviewing the diagnostic JSON
```

Confirm the selection is active and has every product balance:

```bash
"$PY" manage.py shell <<'PY'
import os
from apps.core.models import InventoryBalance, Location, Product
location = Location.objects.filter(pk=int(os.environ['SELECTED_LOCATION_ID']), active=True).first()
if not location:
    raise SystemExit('Selected location does not exist or is inactive.')
missing = [p.name for p in Product.objects.all()
           if not InventoryBalance.objects.filter(product=p, location=location).exists()]
print('selected:', location.pk, location.code, location.name)
print('products:', Product.objects.count(), 'missing balances:', len(missing))
if missing:
    raise SystemExit('Refusing: selected location is missing balances: ' + ', '.join(missing[:10]))
PY
```

Run the dry-run repair. This validates everything and creates a backup plus audit report, but
does not change the database:

```bash
"$PY" manage.py repair_location_integrity \
  --location-id "$SELECTED_LOCATION_ID" \
  --backup-dir "$BACKUP_DIR" \
  --dry-run
```

Expected:
- `Backup: ...` and `Audit report: ...`
- `DRY RUN: no location or Product.stock writes were made.`
- No change to `Location.is_default` or `Product.stock`.

Review the newest `integrity-repair-*.json` audit and the backup checksum. Confirm:

- [ ] Selected location code/name is correct.
- [ ] The audit's `before` section matches the diagnostic blockers.
- [ ] The backup checksum matches the printed SHA-256.
- [ ] The backup can be opened by SQLite.

---

## 6. Confirmed location repair

Only after Section 5 review and data-owner approval:

```bash
"$PY" manage.py repair_location_integrity \
  --location-id "$SELECTED_LOCATION_ID" \
  --backup-dir "$BACKUP_DIR" \
  --write --confirm-repair
```

The command:
- Refuses non-SQLite databases.
- Refuses missing or negative balances at the selected location.
- Updates exactly one `Location.is_default`.
- Rebuilds `Product.stock` from balances at the selected location.
- Does not modify non-default `InventoryBalance` rows.
- Rolls back if post-repair diagnostics fail.

Expected: `Repaired default location to <CODE>; rebuilt Product.stock for <N> products.`

Rerun the diagnostic and require exit `0`:

```bash
"$PY" manage.py diagnose_location_integrity --json \
  > "$BACKUP_DIR/location-integrity-after-repair-$TS.json"
echo "diagnose exit=$?"
```

Expected: `ok: true`, exactly one default, zero missing balances, zero mismatches, zero
duplicates, zero negative values. If it fails, stop and restore the Section 3 backup before
retrying.

---

## 7. Apply migration `0007_location_one_default` to SQLite

Only after Section 6 passes for the **original SQLite database**:

```bash
"$PY" manage.py showmigrations core
"$PY" manage.py migrate core 0007
"$PY" manage.py migrate
```

Expected:
- `showmigrations` shows `[X] 0007_location_one_default` after migration.
- `migrate` reports no pending migrations.
- `diagnose_location_integrity` still exits `0`.

Verify the constraint is present:

```bash
sqlite3 "$SOURCE_DB" ".schema core_location"
```

Expected: the schema includes a conditional unique constraint named
`one_default_location`.

Do not proceed if the constraint is missing or the diagnostic regressed.

---

## 8. Prepare the PostgreSQL staging target

Use a disposable staging database. Do not reuse the production database name. Set
production-style values in the shell for the target only:

```bash
export DATABASE_ENGINE=postgres
export DATABASE_NAME=grocerypilot_staging
export DATABASE_USER=grocerypilot
export DATABASE_PASSWORD='<staging-only-password>'
export DATABASE_HOST=127.0.0.1
export DATABASE_PORT=5432
export DJANGO_DEBUG=false
export DJANGO_SECRET_KEY='<staging-only-non-default-secret>'
export DJANGO_ALLOWED_HOSTS='staging.example.com'
export DJANGO_CSRF_TRUSTED_ORIGINS='https://staging.example.com'
export DJANGO_SECURE_SSL_REDIRECT=true
```

Create an empty database if needed:

```bash
psql -h "$DATABASE_HOST" -p "$DATABASE_PORT" -U "$DATABASE_USER" -d postgres \
  -c "CREATE DATABASE $DATABASE_NAME;"
```

Apply migrations and run the read-only readiness command:

```bash
"$PY" manage.py migrate
"$PY" manage.py verify_cutover_readiness --json \
  > "$BACKUP_DIR/readiness-staging-before-import-$TS.json"
echo "readiness exit=$?"
```

Expected on a fresh, fully migrated staging target:
- `status: "pass"` and `blockers: []`.
- Exactly one `MAIN` default location and no product mismatches.
- `migrations.pending` is empty.
- Configuration warnings may remain for CSRF/TLS only if the deployment handles them at the
  proxy. Do not ignore configuration blockers.

If readiness is blocked, fix the target or configuration and rerun. Do not import data yet.

Take the PostgreSQL backup from Section 3.2 before the next write.

---

## 9. Dry-run the SQLite-to-PostgreSQL migration

The migration command refuses a non-PostgreSQL target, source/target identity, pending target
migrations, a dirty non-fresh target without `--replace-target`, and source integrity
mismatches. A dry run validates and exports but does not write PostgreSQL.

```bash
"$PY" manage.py migrate_sqlite_to_postgres \
  --source-sqlite "$SOURCE_DB" \
  --backup-dir "$BACKUP_DIR" \
  --dry-run
```

Expected:
- `Source and target validation passed.`
- SQLite backup path and SHA-256 printed.
- Application export path and object count printed.
- `DRY RUN: no writes were made to PostgreSQL.`
- Exit code `0`.

Record:
- [ ] SQLite backup path and checksum.
- [ ] Export JSON path and object count.
- [ ] Target database name and migration state.
- [ ] Any target preflight data warning (a non-fresh target must be resolved or replaced).

If the source integrity check fails, return to Section 4. Do not bypass it.

---

## 10. Confirmed import into the disposable/staging target

Prerequisites:
- [ ] Section 9 dry run passed.
- [ ] PostgreSQL backup from Section 3.2 verified.
- [ ] The target is disposable or has a tested restore path.
- [ ] The target is either freshly migrated or the operator explicitly accepts
      `--replace-target` for this staging database only.
- [ ] Data owner approved the import.

Fresh target:

```bash
"$PY" manage.py migrate_sqlite_to_postgres \
  --source-sqlite "$SOURCE_DB" \
  --backup-dir "$BACKUP_DIR" \
  --write-target --confirm-target
```

Disposable staging target that already contains a previous rehearsal:

```bash
"$PY" manage.py migrate_sqlite_to_postgres \
  --source-sqlite "$SOURCE_DB" \
  --backup-dir "$BACKUP_DIR" \
  --replace-target \
  --write-target --confirm-target
```

`--replace-target` deletes existing application data on the target. It is safe only for a
disposable/staging database. Never use it on production.

Expected:
- `Import completed and all integrity checks passed.`
- Exit code `0`.
- Post-import comparison reports no model-count, inventory-by-location, default-location, or
  `Product.stock` total mismatch.

The import runs inside a transaction and rolls back on validation failure. If it fails, keep
the app offline, preserve the output, restore the Section 3.2 PostgreSQL backup if necessary,
fix the source, and repeat the rehearsal.

---

## 11. Post-import validation

### 11.1 Read-only readiness

```bash
"$PY" manage.py verify_cutover_readiness --json \
  > "$BACKUP_DIR/readiness-staging-after-import-$TS.json"
echo "readiness exit=$?"
"$PY" manage.py diagnose_location_integrity --json \
  > "$BACKUP_DIR/location-integrity-postgres-$TS.json"
echo "diagnose exit=$?"
```

Expected: both exit `0`, readiness `status: "pass"`, and no blockers.

### 11.2 Django and backend checks

```bash
"$PY" manage.py check
"$PY" manage.py showmigrations core
"$PY" manage.py release_readiness
```

Expected:
- `System check identified no issues`.
- All core migrations are `[X]`, including `0007_location_one_default`.
- `release_readiness` exits `0` and prints `Release readiness passed`.

`release_readiness` is not fully read-only: it creates `STATIC_ROOT` if missing and runs
`collectstatic --dry-run`. Run it only in the deployment/staging environment where that is
acceptable. `verify_cutover_readiness` itself never creates the directory.

### 11.3 Application smoke tests on PostgreSQL

Run the focused backend tests against the staging configuration when the database user has
`CREATEDB` (Django creates a separate test database):

```bash
"$PY" manage.py test \
  apps.core.test_deployment \
  apps.core.test_location_integrity \
  apps.core.test_cutover_readiness -v 1
```

Then start the staging backend and check the API:

```bash
"$PY" manage.py runserver 0.0.0.0:8000
```

In another terminal:

```bash
curl -fsS http://127.0.0.1:8000/api/products/ > /dev/null && echo "products OK"
curl -fsS http://127.0.0.1:8000/api/locations/ > /dev/null && echo "locations OK"
```

Manual staging checks (record pass/fail for each):

- [ ] Admin/POS login works and role permissions are unchanged.
- [ ] Storefront sign-in/sign-up dialog works and checkout creates an `Order`.
- [ ] Product stock and location inventory match the source.
- [ ] A POS sale decrements the selected location balance and `Product.stock`.
- [ ] A purchase increments stock and writes a movement.
- [ ] A return respects the remaining returnable quantity.
- [ ] A stock transfer completes once and is idempotent on repeat.
- [ ] Cashier receives `403` for admin-only settings/transfer actions.
- [ ] Reports and order history show the imported records.
- [ ] Static assets load through the staging frontend/proxy.

### 11.4 PostgreSQL backup after import

```bash
pg_dump -h "$DATABASE_HOST" -p "$DATABASE_PORT" -U "$DATABASE_USER" \
  -Fc -d "$DATABASE_NAME" \
  > "$BACKUP_DIR/postgres-staging-after-import-$TS.dump"
pg_restore --list "$BACKUP_DIR/postgres-staging-after-import-$TS.dump" > /dev/null
sha256sum "$BACKUP_DIR/postgres-staging-after-import-$TS.dump" \
  | tee "$BACKUP_DIR/postgres-staging-after-import-$TS.dump.sha256"
```

---

## 12. Release-readiness and cutover criteria

A staging rehearsal is complete only when all of the following are true:

| Gate | Command | Pass criterion |
| --- | --- | --- |
| Django checks | `manage.py check` | exit `0`, no issues |
| SQLite diagnosis | `manage.py diagnose_location_integrity` | exit `0`, `ok: true` |
| Readiness | `manage.py verify_cutover_readiness` | exit `0`, `status: pass`, zero blockers |
| QA audit (if cleanup is planned) | `manage.py audit_qa_records` | exit `0`, empty blocking risks, reconciliation plan approved |
| QA reconciliation (if cleanup is planned) | `manage.py cleanup_qa_reconcile` | dry-run exits `0`; write applies atomically, rollback on mismatch, post-write verification passes |
| Migration dry run | `manage.py migrate_sqlite_to_postgres --dry-run` | exit `0`, source/target validation passed |
| Confirmed import | `migrate_sqlite_to_postgres --write-target --confirm-target` | exit `0`, all integrity checks passed |
| Post-import diagnosis | `manage.py diagnose_location_integrity` (PostgreSQL env) | exit `0`, `ok: true` |
| Migration state | `manage.py showmigrations core` | all `[X]`, including `0007` |
| Release readiness | `manage.py release_readiness` | exit `0`, no failures |
| Backups | SQLite and PostgreSQL | checksums recorded and verified |
| Smoke tests | Section 11.3 | all required checks pass |
| Rollback | Section 13 | restore path rehearsed |

Do **not** cut over production if any gate fails or if any of these decisions is unresolved.

---

## 13. Rollback points

| Point | Trigger | Action |
| --- | --- | --- |
| Before QA cleanup | Cleanup audit is wrong or approval missing | Do nothing; no write has occurred. |
| During QA cleanup | Deletion fails or unexpected relation appears | Transaction rolls back; preserve audit; restore backup if needed. |
| Before repair | Dry-run or audit review fails | Do nothing; no write has occurred. |
| During repair | Post-repair diagnostics fail | Command rolls back; restore Section 3.1 backup if the process is interrupted. |
| After repair, before migration | Diagnostic regressed | Restore Section 3.1 backup, rerun diagnosis, repeat Section 5. |
| During 0007 migration | Migration fails | Keep app offline, restore Section 3.1 backup, rerun diagnosis and migration. |
| Before PostgreSQL import | Dry run or backup fails | Do nothing; target is unchanged. |
| During PostgreSQL import | Transaction or validation fails | Import transaction rolls back; restore Section 3.2 PostgreSQL dump if necessary. |
| After import | Smoke test or readiness fails | Keep app offline; restore the pre-import PostgreSQL dump; fix and rehearse again. |
| Production cutover | Live validation fails | Stop writes, restore the pre-cutover PostgreSQL dump, or revert to SQLite using the verified pre-migration SQLite backup. |

Returning to SQLite after cutover deliberately loses writes made while PostgreSQL was live.
Reconcile them separately. Keep all SQLite and PostgreSQL backups read-only for the agreed
retention period.

---

## 14. Unresolved operator decisions

These are **not** automated and must be decided before a production cutover:

1. Which location becomes the only default. The diagnostic currently shows `MAIN` and
   `DEMO-MAIN`; the missing balances are at `DEMO-MAIN`. Confirm `MAIN` has balances for
   every product before selecting it.
2. Whether the QA customer/orders and the linked login user `qa_store_20261211` should be
   removed. Cleanup requires a passing `audit_qa_records` result and an operator-approved
   stock/movement reconciliation plan. The cleanup command deletes only the customer/orders
   and always retains the user.
3. Whether the staging target is disposable or shared, and who owns its restore.
4. The final maintenance window, write-freeze owner, and traffic-switch mechanism.
5. Production secret management, allowed hosts, CSRF trusted origins, TLS redirect, and HSTS.
6. Backup retention period and the person responsible for verifying restores.
7. Approval to touch production. This runbook only rehearses on staging.

---

## 15. Command quick reference

```bash
# Read-only inventory/readiness
"$PY" manage.py diagnose_location_integrity --json
"$PY" manage.py verify_cutover_readiness
"$PY" manage.py verify_cutover_readiness --json

# Read-only QA reconciliation audit (MANDATORY before any cleanup; exit 0 required)
"$PY" manage.py audit_qa_records \
  --customer-username qa_store_20261211 \
  --order-id 4 --order-id 5
"$PY" manage.py audit_qa_records \
  --customer-username qa_store_20261211 \
  --order-id 4 --order-id 5 \
  --json > "$BACKUP_DIR/qa-audit.json"

# Backup
sqlite3 "$SOURCE_DB" ".backup '$BACKUP_DIR/sqlite-$TS.sqlite3'"
sha256sum "$BACKUP_DIR/sqlite-$TS.sqlite3"

# Optional QA cleanup + stock reconciliation (only after a passing audit and an
# approved plan; dry-run first; write requires --write --confirm-reconciliation
# and --approval-reference)
"$PY" manage.py cleanup_qa_reconcile \
  --customer-username qa_store_20261211 \
  --order-id 4 --order-id 5 \
  --movement-id 44 --movement-id 45 \
  --expect '187,1,28,30,28,30,44|45' \
  --approval-reference "$APPROVAL_REFERENCE" \
  --backup-dir "$BACKUP_DIR/qa-reconcile" \
  --report-dir "$BACKUP_DIR/qa-reconcile-reports" \
  --dry-run
"$PY" manage.py cleanup_qa_reconcile \
  --customer-username qa_store_20261211 \
  --order-id 4 --order-id 5 \
  --movement-id 44 --movement-id 45 \
  --expect '187,1,28,30,28,30,44|45' \
  --approval-reference "$APPROVAL_REFERENCE" \
  --backup-dir "$BACKUP_DIR/qa-reconcile" \
  --report-dir "$BACKUP_DIR/qa-reconcile-reports" \
  --write --confirm-reconciliation

# Legacy inspection-only cleanup (does NOT restore stock or delete movements;
# do not use it for an approved stock reconciliation)
"$PY" manage.py cleanup_qa_records \
  --customer-mobile 9876501234 \
  --order-number WEB-120903838298 \
  --order-number WEB-120920711411 \
  --backup-dir "$BACKUP_DIR" \
  --dry-run

# Repair (dry-run first; write requires both flags)
"$PY" manage.py repair_location_integrity \
  --location-id "$SELECTED_LOCATION_ID" --backup-dir "$BACKUP_DIR" --dry-run
"$PY" manage.py repair_location_integrity \
  --location-id "$SELECTED_LOCATION_ID" --backup-dir "$BACKUP_DIR" \
  --write --confirm-repair

# SQLite migration 0007 after integrity passes
"$PY" manage.py migrate core 0007
"$PY" manage.py migrate

# Staging PostgreSQL
"$PY" manage.py migrate
"$PY" manage.py verify_cutover_readiness --json
"$PY" manage.py migrate_sqlite_to_postgres \
  --source-sqlite "$SOURCE_DB" --backup-dir "$BACKUP_DIR" --dry-run
"$PY" manage.py migrate_sqlite_to_postgres \
  --source-sqlite "$SOURCE_DB" --backup-dir "$BACKUP_DIR" \
  --write-target --confirm-target
"$PY" manage.py release_readiness
```
