# Change history

## 1.2.2 - tracking label 1.22

- Replaced weekly bars with interactive line graphs, comparisons and suggested campaign checks. Link counts now use a dot plot.
- Deferred weekly recipient data until requested and improved retry coverage and contact checks.

## 1.2.1 - tracking label 1.21

- Prioritised new reports and outstanding follow-up windows, with bounded Week catch-up for known sends.
- Added the first complete save time and access to saved reports during sync.
- Distinguished in-progress windows, requests started before the deadline, legacy snapshots and incomplete refreshes.

## 1.2.0 — tracking label 1.20

- Placed the calendar beside recent sends, moved setup into Settings and added a follow-up window selector above campaign results.
- Collapsed advanced date controls and the Insights calendar to prioritize reports.

## 1.1.9 — tracking label 1.19

- Added local CSV domain exclusions for outreach, including subdomains.
- Labeled homepage and deeper clicks and added Contact with editable subject and body templates.

## 1.1.8 — tracking label 1.18

- Made Calendar the home view and grouped graphs under Insights. Added Internal and External list assignments.
- Added campaign follow-ups for 24 hours and seven days, local statuses and pending-only CSV export.

## 1.1.7 — tracking label 1.17

- Restored a light interface. Cached campaign list fields separately and deferred activity requests until needed.
- Added an early send preview for large libraries and a local startup timing readout.

## 1.1.6 — tracking label 1.16

- Added compact full-width navigation, individual audience views and scrollable sync logs.
- Prioritized recent sends and activity. Calendar and recipient rankings render on demand.

## 1.1.5 — tracking label 1.15

- Separated review and sync locks. Review reads campaign revisions, pending IDs and activity in one SQLite snapshot. Audience selection skips unrelated cached campaigns before decoding full records.
- Added monthly type comparisons, click-to-open and unsubscribe rates. Manual validation pending.

## 1.1.4 — tracking label 1.14

- Added reader segment counts, filtering, activity comparisons and reasons on screen and in CSV.
- Preserved the sync options and SQLite layout. This beta is for manual validation.

## 1.1.3 — tracking label 1.13

- Parallel report requests and bounded activity prefetch, gzip negotiation, shared rate-limit handling and one prepared member lookup per audience per sync.
- Sync progress shows elapsed time, preflight and save timings, request counts, retries and aggregate endpoint timings.
- Added a local campaign index and cached dashboard summaries. The browser reloads only changed campaigns. Hidden analytics wait until requested.
- Campaign date sorting now starts with the most recent send. Most clicks remains available.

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
