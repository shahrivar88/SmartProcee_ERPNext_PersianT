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

Download reading and retention deletion serialize on a per-operation Redis lock keyed by the operation name. The lock has a 30-second expiry, waits at most 10 seconds, and is released as soon as the workbook bytes are read or deletion finishes; it is never held during the HTTP response transfer. The short-lived active-download marker remains as a defensive check in both paths.

## Retention

After a new export is persisted, verified and marked `Completed`, retention keeps the latest three completed exports with an available private file for that owner. Other available completed exports are expired: their verified File records and physical files are deleted and only then are their operation `file_url`/`file_name` links cleared. Operation history is never deleted. Failed, cancelled and running exports never trigger cleanup and never invalidate earlier exports. Retention is isolated by operation owner; Administrator visibility follows the existing rules.

Existing orphan files from versions before 1.2.3 are not touched by the new cleanup. They require separate explicit approval.

## Migration and rollback

No DocType schema migration is required. Stages and the File record id are stored in the existing operation `detail` JSON. `bench migrate` is still the standard deploy step for app metadata/assets. On PRE, `bench migrate` completed with exit code 0 after Helpdesk's `after_migrate` NLTK corpus download (`averaged_perceptron_tagger_eng`, `punkt_tab`, `brown`) finished; the download was network-throttled, not a migration deadlock.

Rollback: revert the app checkout/image to tag `v1.2.2` / commit `b086891`, clear cache and restart web and worker processes. Existing operation and File records remain readable by v1.2.2. Old exports created by v1.2.2 keep their old orphan base files; do not delete them without separate approval. For a deployment derived from the current running PRE image, preserve the previous image tag/digest and override ordering; do not rebuild from stale host `custom_apps` because the host accounting source is 0.9.0 while the running image carries 1.0.2.

## Benchmark status

Measured on the existing PRE environment (`erp.local`, Frappe 16.60.2, ERPNext 16.60.0) with the real 29,973-record dataset. The old implementation baseline from the diagnostic run was about 399 seconds for the same 29,973 records.

| Measurement | Result |
| --- | --- |
| Full export worker duration (PTOP-00085) | 25.328 s (started_at → finished_at) |
| Browser full export click → Completed | 28.975 s |
| Browser full export click → automatic download | 28.829 s |
| Full export output | 17 worksheets, 29,973 rows, 3,755,717 bytes |
| Instrumented in-process export (PTOP-00086) | 23.765 s worker / 23.826 s measured |
| Database statements / commits (instrumented, includes setup and verification) | 167 SQL statements, 31 commits |
| Workbook build / file create / file verify | 18.088 s / 0.091 s / 0.031 s |
| Peak RSS (instrumented process, Frappe baseline 120.2 MiB) | 187.6 MiB |
| Filtered export 152 rows (`smartprocee_erpnext_persiant`, translation desc) | 2.133 s |
| Filtered export 996 rows (`erpnext`, search Invoice, translated, source_text desc) | 4.019 s |
| 30,000-row synthetic workbook in memory | 16.914 s build, 18.398 s read, 1,271,565 bytes, 96.5 MiB peak RSS |
| 100,000-row synthetic workbook in memory | 55.279 s build, 60.565 s read, 4,216,577 bytes, 202.0 MiB peak RSS |

Speed-up from the 399-second baseline to the measured 25.328-second worker duration is about 93.7% (browser-to-download 28.829 s is about 92.8% faster). The 30-second target for approximately 30,000 records is met on PRE. The in-memory 100,000-row workbook benchmark completed without importing 100,000 rows into the operational database.

### Content equivalence on PRE

- The downloaded full workbook matches the unchanged grid retrieval path (`service.get_rows` paged 100 at a time) for all 29,973 rows: 0 missing rows, 0 extra rows, 0 field differences.
- Compared with the preserved v1.2.2 export `PTOP-00026`: same 17 sheets, same headers, same 29,973 identities/source text/context/order; only 13 translation-value cells differ, all in the translation columns (values changed by the post-PTOP-00026 import operation), not source/identity/order.
- All four browser downloads of `PTOP-00085` (automatic, manual download again, history latest, and after page refresh) had identical size and SHA-256.
- Transient polling test: 2 aborted `operation_status` requests followed by 15 successful responses still reached Completed and auto-downloaded in 27.464 s.
- Refresh recovery test: page was refreshed while `PTOP-00091` was running; export history showed the running operation, reconnect auto-downloaded when it finished.
- Retention test: after 4+ test exports for a dedicated user the oldest export File was removed while the latest three stayed available; `PTOP-00026` and old pre-existing orphan files were untouched. Active-download marker test kept an export through cleanup while marked and removed it after the marker was cleared.

### Concurrency validation on PRE

- 10 simultaneous HTTP downloads of the same completed export: all 10 returned status 200 with valid XLSX bytes and the same SHA-256; maximum duration 0.829 s.
- External per-operation lock held: a real HTTP download blocked until release and then returned 200 with valid matching bytes; retention cleanup also waited and resolved cleanly. The oldest export expired and a newly completed export remained available.
- Natural race: 36 hammered HTTP requests issued while retention cleanup ran; all returned 200 with valid payloads, 0 server errors and 0 invalid payloads.
- Active-download marker TTL was confirmed to expire (`true` before expiry, `false` after 2 s).
- Workbook bytes are deterministic across calls after fixing the openpyxl `docProps/core.xml` modified timestamp; repeated `build_workbook([])` calls returned identical bytes.

## Known limitations

- Automatic browser download depends on browser policy for downloads triggered after an asynchronous poll; the manual button and history actions are always available and the UI does not claim completion of a download when the browser blocks it.
- Active download protection combines a short-lived cache marker with the per-operation Redis lock; lock waiting is bounded to 10 seconds and the marker remains a defensive check.
- Existing v1.2.2 orphan files (`persian-translations-PTOP-*.xlsx` base files) are left untouched pending explicit approval.
- Large-scale browser download and 100,000-record integration tests are not verified on this environment because no disposable site is available.
- The Helpdesk NLTK corpus lives in the backend container writable layer; a fresh container recreation will require downloading it again while outbound access is slow.
