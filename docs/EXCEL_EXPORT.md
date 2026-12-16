# Excel export lifecycle

This file documents the v1.2.3 Excel export contract. Development rules live in [AGENTS.md](../AGENTS.md). User steps live in [USER_GUIDE.fa.md](USER_GUIDE.fa.md).

## Pipeline

`start_export()` creates a `Persian Translation Operation` (`kind=excel_export`) and queues `run_operation` on the `long` queue. Starting an export no longer cleans up earlier exports.

The worker runs `export_engine.collect_rows` once:

- one SQL query selects the matching source rows in the same order and with the same search narrowing as the grid;
- metadata prefetch runs once for the whole set;
- translation values use operation-local references to Frappe's existing merged translation/override/catalogue caches, with the existing precedence and context fallback;
- exact search, status and kind filters run once in Python;
- payload sorting runs once after the full filtered list is built; SQL sorting stays in SQL with the existing tiebreaker;
- there is no per-output-page `get_rows` loop, count query, installed-app discovery, scan-status read or repeated full-dataset evaluation.

Workbook generation uses openpyxl write-only mode. Worksheets, worksheet order, titles, headers, column widths, frozen header, row order, text-cell protection and import identity fields are preserved. The response is still a normal `.xlsx` accepted by `read_workbook` and the import preview/apply path.

## Stages and progress

Each stage is stored in the operation's `detail` JSON:

1. `queued`
2. `reading`
3. `resolving` (candidate counter, not a final percentage)
4. `building`
5. `saving`
6. `verifying`
7. `completed`

`failed` and `cancelled` are terminal alternatives. The running dialog uses an indeterminate bar; the final `processed == planned` progress is written only when the file is saved and verified. Heartbeats and cancellation checks run at stage transitions and bounded row chunks (default every 5,000 rows during resolution).

## Private file persistence

The worker creates the workbook through the standard `File` document with `content`, `is_private=1` and an unattached record. This goes through Frappe's normal File validation and private-file ownership rules and writes one physical file. In Frappe 16.60.2 the older low-level `frappe.utils.file_manager.save_file()` path wrote a base file and then `File.before_insert()` wrote a second hash-suffixed file; this path avoids that duplicate.

The worker verifies the File row, private URL inside `private/files`, owner, `.xlsx` suffix, size and content hash (using Frappe's `get_content_hash` helper) before marking the operation `Completed`. Lease ownership and cancellation are re-read with a locking current read after the File insert; verification, the completion update and the File row share one transaction so a failed verification rolls the File back and `File.on_rollback` removes the new physical workbook. The short `verifying` step is therefore transactional rather than separately pollable.

## Download

`download_export(name)` remains a GET endpoint guarded by System Manager, owner-or-Administrator and private File checks. It resolves the operation's own File row, verifies the path is inside the site's `private/files` folder, refuses missing files with a controlled Persian error, and streams the bytes. The frontend uses a hidden same-origin anchor (no popup window and no public URL). Automatic download runs once per operation per browser session after `Completed` with `file_available=true`; a visible manual button remains if automatic download is blocked. Export history and the operations list also offer manual download/download again, and history offers download latest.

File deletion checks the operation kind, owner, File ownership, private flag, exact file ownership match, unattached status (or attachment to the same operation), no active operation referencing the same URL, no active download marker, and the resolved path inside `private/files`.

## Retention

After a new export is persisted, verified and marked `Completed`, retention keeps the latest three completed exports with an available private file for that owner. Other available completed exports are expired: their verified File records and physical files are deleted and only then are their operation `file_url`/`file_name` links cleared. Operation history is never deleted. Failed, cancelled and running exports never trigger cleanup and never invalidate earlier exports. Retention is isolated by operation owner; Administrator visibility follows the existing rules.

Existing orphan files from versions before 1.2.3 are not touched by the new cleanup. They require separate explicit approval.

## Migration and rollback

No DocType schema migration is required. Stages and the File record id are stored in the existing operation `detail` JSON. `bench migrate` is still the standard deploy step for app metadata/assets.

Rollback: revert the app checkout/image to tag `v1.2.2` / commit `b086891`, clear cache and restart web and worker processes. Existing operation and File records remain readable by v1.2.2. Old exports created by v1.2.2 keep their old orphan base files; do not delete them without separate approval.

## Benchmark status

- Baseline (diagnostic evidence, operational environment): 29,973 rows, 17 worksheets, 3,756,096 bytes, about 399 seconds, old export repeatedly called the grid retrieval path.
- v1.2.3 end-to-end timing, query/commit counts and 100,000-row benchmark require an owner-approved disposable site. No disposable site exists on this bench, and synthetic tests were deliberately not run on the operational site. Measure with `bench --site <disposable-site> run-tests --module smartprocee_erpnext_persiant.persian_translation.tests.test_export_v123` and record query counts, commits, peak memory, workbook build time, file save time, worksheet count, row count and semantic content comparison.
- The 30-second target is an engineering objective and is not claimed as verified until that isolated benchmark is run.

## Known limitations

- Automatic browser download depends on browser policy for downloads triggered after an asynchronous poll; the manual button and history actions are always available and the UI does not claim completion of a download when the browser blocks it.
- Active download protection is a short-lived cache marker set by `download_export`; it is best-effort detection for concurrent retention cleanup.
- Existing v1.2.2 orphan files (`persian-translations-PTOP-*.xlsx` base files) are left untouched pending explicit approval.
- Large-scale browser download and 100,000-record integration tests are not verified on this environment because no disposable site is available.
