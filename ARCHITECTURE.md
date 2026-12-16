# Architecture review and beta acceptance

## Findings in the supplied 1.0.3 ZIP

The ZIP superseded an older repository checkout. It already enabled WAL, a 60-second SQLite busy timeout, bounded HTTP retries with Retry-After, three workers, ID-based partial recovery, supplementary endpoint warnings and a lightweight status endpoint. Connecting triggered a sync. A missing initial-complete flag or pending retry could request the entire campaign listing. Completed futures retained large reports until the pool drained. Browser batches ultimately stored the entire history. Weekend events were attributed to Friday. The supplied HTML had no CSV download control.

## Data and failure boundaries in 1.1.0

- One local process, one sync lock, three download workers and a coordinator that commits one campaign and its retry checkpoint together. The audience cache is shared per list and updated only after a full page sequence. Network operations occur outside write transactions. Do not run two copies against one database.
- Existing tables remain campaigns(id, data) and settings(name, data). Preflight validates column types and keys, runs SQLite integrity_check, parses campaign JSON one record at a time and reports Singapore dates, years, coverage, logical database size and previous success. The size excludes WAL and shared-memory sidecars. The database panel describes the snapshot before the run. Unsupported layouts block sync. The only new persistent setting needed is last_success. Older failed history may lack a recoverable prior success date.
- Listing uses sent status and since_send_time one second before midnight with a local inclusive boundary check. Pagination errors fail the affected endpoint. Missing core reports or activity fail the campaign. Supplementary failures, unresolved identities and activity gaps mark a partial. A partial cannot displace a complete record. Reduced per-person event coverage or missing old URLs also prevent replacement. Intentional upstream deletions can therefore require manual review. A failed refresh retains previous data and a pending ID.
- Stop is cooperative. A request already in progress, an SQLite check or a commit can finish first. Retry reads pending IDs plus stored partial records. Status displays the last attempt. Pending IDs survive restarts, including campaigns outside the latest time window.
- Browser overview batches retain clickers, click events and daily open counts. Full recipient events load on demand. Browser memory still scales with click volume. Preflight and reloading overviews still scan the local history. No production memory benchmark has been performed.
- All Mailchimp requests are GET requests. Account verification uses the API root. The local server checks host and a random session token. Keys remain process-local. Avoid sharing the local session.

## Performance changes in 1.13

- The existing campaigns table remains authoritative. An additive campaign_index table stores per-ID revisions, title, date, partial status and a derived overview. SQLite triggers invalidate those fields on insert, replace, update and delete. Conditional cache fills check the revision so an older read cannot replace newer summary data. The index contains confidential information and is covered by the same local storage and deletion rules as the original history.
- Preflight keeps the schema, write probe and full integrity check. It uses indexed metadata and only parses missing records. The browser requests batches of up to 40 changed overviews after sync, sorts by parsed send timestamp, groups calendar sends in one pass and defers hidden analytics. The six-month review retains one response of at most 16 MiB in memory keyed by database, audience, Singapore date, revisions and pending IDs. Sync or local deletion clears it.
- Three campaign workers overlap independent report endpoints. Six simultaneous HTTP requests are allowed across the process, including member and activity requests. After the first full activity page, remaining pages can be fetched in pairs and joined by offset. Changing totals, gaps and cross-page recipient overlaps block replacement. Rate-limit responses share a cooldown. GET requests negotiate gzip. Campaign listings select only the fields used and paginated reports omit navigation metadata. Raw event details are preserved.
- Per-endpoint timings include HTTP and parsing, exclude waiting for a network slot, and can overlap. Total sync duration ends before writing the final history setting and browser refresh. The caller still requests every selected campaign. Large audiences, server throttling and many activity pages can dominate a real run.

### Offline measurements

Single runs on the cloud Linux computer with Chromium and 1,000 synthetic recipients per campaign. The test uses padded events, 2% clickers and 60 ms fixed latency per simulated request. A one-week sync adds twelve campaigns with 51 requests in each version. Sync duration is measured after dashboard loading. First and repeat dashboard timings include navigation through campaign button visibility. Filter timing averages three synchronous render calls and excludes painting.

| History | Metric | 1.12 | 1.13 |
|---|---|---:|---:|
| 501 MiB | Sync | 2.298 s | 0.747 s |
| 501 MiB | First dashboard | 2.684 s | 2.180 s |
| 501 MiB | Repeat dashboard | 2.440 s | 0.476 s |
| 501 MiB | Filter | 46 ms | 13 ms |
| 1,001 MiB | Sync | 3.186 s | 0.878 s |
| 1,001 MiB | First dashboard | 4.813 s | 3.596 s |
| 1,001 MiB | Repeat dashboard | 4.152 s | 0.545 s |
| 1,001 MiB | Filter | 75 ms | 30 ms |

Run `PYTHONPATH=. python tests/benchmark.py 500 1000` with Python Playwright and /usr/bin/chromium. To compare another version point PYTHONPATH at its extracted app.py and index.html. The benchmark uses temporary synthetic databases and mocks the API function, so it does not measure real Mailchimp throughput, TLS, compression or Windows performance.

## References and release checks

Reviewed Mailchimp's generated Marketing Python SDK 3.0.80 documentation for campaign filters, list member changes and report endpoints. See [campaign listing](https://mailchimp.com/developer/marketing/api/campaigns/list-campaigns/), [reports](https://mailchimp.com/developer/marketing/api/reports/) and [official SDK](https://github.com/mailchimp/mailchimp-marketing-python).

Before production use, validate on an authorised Windows machine with a separate backed-up copy. Compare counts before and after upgrade, verify connection alone imports nothing, compare one recent and one older campaign to Mailchimp, interrupt a sync, restart, retry, check Singapore midnight boundaries and review exported CSV locally. Check 404 and 429 handling on synthetic fixtures. Verify the Windows launcher and Outlook handoff without sending. Do not upload results containing client information.

Full reconciliation, attribution of automated events, deduplication, current marketing permissions and adjusted scoring remain future work.
