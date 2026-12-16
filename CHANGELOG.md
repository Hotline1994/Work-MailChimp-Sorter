# Change history

## 1.1.2 — tracking label 1.12

- Added a local, read-only API diagnostic with redacted results.
- Added six-month reader review, weighted campaign type comparisons, domain and geography trends, send-hour breakdown and repeated-link analysis.
- Campaign JSON now optionally stores open tracking state, country code and time zone. Older snapshots remain readable. No schema migration or historical campaign download.

## 1.1.1 — storage reliability patch

- Check file access and roll back a test write before downloading. Added an offline Windows database check.
- Keep the campaign writer open during sync, with independent transactions per campaign. Stop on read-only errors and retain the saved queue for retry. No schema change.

## 1.1.0 — internal beta

- Account verification is separate from sync. Added five-day, 22-day, full history, targeted retry and cooperative stop controls.
- Added SQLite preflight, retry checkpoints, bounded downloads and checks against reduced activity coverage.
- Reduced browser history payloads and added on-demand full reports.
- Added weekday recipient analytics by Singapore click date, cached subscription status, ranking CSV and weekly CSV.
- Preserved both 1.0.3 SQLite tables. No historical reimport is required.

## 1.0.3 — supplied baseline

Campaign titles in sync progress, partial-download warnings, hash-based identity recovery, member cache, original calendar and local SQLite history.
