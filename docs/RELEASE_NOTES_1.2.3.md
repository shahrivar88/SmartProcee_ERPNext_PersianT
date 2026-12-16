# Release notes — Persianizer v1.2.3

## Highlights

- Reliable automatic and manual Excel download, export history and download again/latest.
- Staged progress and bounded error-handling polling.
- One-pass export retrieval and write-only workbook generation.
- Latest-three successful export retention with safe private-file cleanup.
- Per-operation synchronization between HTTP download reads and retention cleanup.
- Version-aware historical catalogue provenance; `fa.csv` remains unchanged.
- Deterministic workbook bytes across repeated calls.

## Validated versions

| Component | Version |
|---|---|
| Frappe | 16.60.2 |
| ERPNext | 16.60.0 |
| Accounting application | 1.0.2 (validated availability, no transactions created) |
| Persianizer | 1.2.3 |

Supported range remains Frappe/ERPNext `>=16.0.0,<17.0.0`.

## Measured performance on the real 29,973-record dataset

- Baseline diagnostic export: ~399 seconds.
- v1.2.3 worker duration: 25.328 seconds; browser click-to-download: 28.829 seconds; click-to-completed: 28.975 seconds.
- 17 worksheets, 29,973 rows, 3,755,717 bytes; 167 SQL statements and 31 commits in the instrumented run; workbook build 18.088 s, file create 0.091 s, verify 0.031 s; peak RSS 187.6 MiB.
- In-memory synthetic workbook: 30,000 rows build 16.914 s / read 18.398 s / 96.5 MiB peak; 100,000 rows build 55.279 s / read 60.565 s / 202.0 MiB peak.
- Content equivalence: 29,973 rows vs the grid path, 0 missing, 0 extra, 0 field differences.

## Executed tests

- Main validation run: 46 tests passed (export module, endpoint contract, existing export security).
- Post-hardening affected tests: 28 passed (lifecycle/security/provenance/existing export).
- Targeted re-run after the determinism fix: 5 passed (3 catalogue integrity tests and 2 workbook/round-trip tests, including both deterministic workbook checks).
- Excel round-trip tests: 7 passed.
- Main safe-module run: 107 tests executed on the final image, 107 passed, 0 failed, 0 skipped (the first run exposed the deterministic-timestamp failure; it was fixed and the full safe set was re-run).
- Additional safe modules: 22 tests (read-only navigation/fixture checks, scan-menu schema helpers and font-upload rejection checks) executed, 22 passed, 0 failed, 0 skipped.
- Unique coverage across all runs: 176 of 291 test methods executed, 0 failed, 0 skipped; 115 destructive/operational-data mutation tests were intentionally not executed on the operational site (operations 41, snapshots 43, scan-index rewrite/reconcile 6, navigation/install/uninstall mutation 7, font activation/lifecycle/permission mutation 14, property-setter/translation mutation 3 and user-settings column-width 1).

## Concurrency validation

- 10 simultaneous HTTP downloads: all 200, valid XLSX, identical SHA-256.
- Held per-operation lock: real HTTP download and retention cleanup both waited and resolved cleanly; oldest export expired, new export remained available.
- Natural race: 36 concurrent HTTP download attempts during cleanup, all 200 with valid payload, zero 5xx.
- Marker TTL expiry confirmed (`true` before expiry, `false` after).

## Catalogue provenance

Three existing `release_check` failures were caused by ERPNext upstream history:
- Batch-selector message with `Qty to Fetch` existed in ERPNext v16.33.0–v16.55.0 and was reworded to `Item Qty` in v16.60.0 (commit `ba2f2d9c9b`).
- Two semi-finished/final-finished goods messages existed in v16.32.0–v16.51.1 and were replaced in v16.52.1 (commit `60593e117ace`).
- `provenance.py` records the exact owner, file path, version span, replacement text and upstream commit evidence; `docs/FRAPPE_COMPATIBILITY.md` summarizes the compatibility rule. `fa.csv` was not modified; `release_check` passes.

## Migration status

Migration completed with exit code 0. The earlier interruption was Helpdesk's `after_migrate` NLTK download (`averaged_perceptron_tagger_eng`, `punkt_tab`, `brown`) being throttled to roughly 18–43 KB/s from the package host, not a code failure. All three packages are now present in `nltk_data`; no Helpdesk source, hooks, patches or global settings were changed. Installed application versions were identical before and after migration.

## Deployment requirements and rollback

- Only deploy a Persianizer layer derived from the current running application image, or first synchronize every host application source tree with the running image and pin all image digests. Do not rebuild the complete image from stale host sources: the host accounting source is 0.9.0 while the running image carries 1.0.2.
- Preserve the previous image tag/digest for rollback; the current deployment uses an additive Persianizer override file ordered after existing overrides.
- Take a verified `bench backup --with-files` before deployment and migrate. No schema migration is required for the export feature itself; the standard site migration updates installed-app metadata and runs after-migrate hooks.
- Rollback: restore the prior override ordering/image tag and recreate the existing services, then clear cache. Do not restore the whole database unless separately approved.

## Remaining limitations

- The `verifying` stage is transactional and not separately observable in polling.
- Active-download protection is best-effort Redis state backed by a per-operation lock; lock waiting is bounded (10 seconds).
- NLTK data lives in the backend container layer and must be downloaded again after a fresh container recreation while outbound access is slow.
- Existing pre-1.2.3 orphan export files remain untouched pending explicit approval.
- Full destructive test modules remain intentionally unexecuted on the operational site.
