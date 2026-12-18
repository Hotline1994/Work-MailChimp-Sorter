# Campaign Insights 1.22 (v1.2.2)

Internal application for Windows. This local application reads Mailchimp Marketing API v3 reports. Python serves the browser interface on loopback and stores history in SQLite. It never sends email or changes audience records.

## Recover from SQLITE_READONLY

1. Close all application consoles. Keep the original folder as a backup. Copy the entire folder, including data and all database sidecars, into a new approved writable local folder. Avoid running inside a ZIP, Program Files, a network share or a synchronised directory.
2. Extract the current program files into that copy. Check Properties on campaigns.sqlite3 and any matching -wal and -shm files. If authorised, clear the Read-only attribute on the copied files. Never remove sidecars. Ask IT about folder write access if it remains blocked.
3. Run Check-Database.bat in the copy. This offline check needs no API key. It checks file access, opens the existing database, attempts a temporary settings insert and rolls it back. It displays the database path and counts. No permissions are changed. Stop if the count or location is unexpected.
4. Once the check passes, launch the copy, reconnect and choose **Retry Failed / Partial**. If the original attempt failed before recording the queue, repeat the intended small window. The check cannot guarantee that write access will persist.

## Install or upgrade from 1.0.3, 1.1.0, 1.1.1, 1.1.2 or 1.1.3

1. Close the app and its console. Back up the **entire folder**, including data and any SQLite sidecar files, on authorised storage. Keep the backup separate.
2. Extract the ZIP. For an upgrade copy only `app.py`, `index.html`, `Start-Mailchimp.bat` and `Check-Database.bat` into the original writable program folder. Leave `data` intact. For a first install put these four files together.
3. Install Python 3.12 or newer. Double-click `Start-Mailchimp.bat` or run `python app.py`. Keep the console open during use. No runtime dependencies are required.
4. Check the existing campaigns before syncing. If an existing database appears empty, close the app and verify its folder. Do not start a historical import to fix a path problem.
5. Open Connection and enter your key locally. This verifies the account and keeps the key in memory until exit. Start small with **Sync 1 Week**. Expand the database check and inspect partial or failed campaigns.

The database is `data/campaigns.sqlite3` beside the app or portable EXE. For older AppData installations, close the app and copy the complete database file set from the original application folder under `%LOCALAPPDATA%` into a new empty data folder. Never overwrite or merge databases. To roll back, reopen the separate pre-upgrade backup. Keep newer history separately.

## Insights in 1.22

Open Insights to compare weekly click and open rates from cached campaign summaries. Select a point to inspect the sends behind it. The two line graphs have independent scales. Weeks run left to right in Singapore time, with weekend sends grouped into Friday. Graphs use send dates even when the separate activity view filters by click date. Expand Click timing and weekly recipients to load activity. Click-date mode also needs recipient activity.

Rates sum unique clickers or unique opens per send and divide by total deliveries. The same person can count once per send. Missing weeks leave gaps. Partial, pending retry and unusable records are omitted. The comparison uses the two latest consecutive closed weeks in the graph that fall fully inside the selected dates. A third week moving in the same direction is highlighted when each week has at least two sends. These are descriptive changes in lifetime rates. Different campaign ages, tracking coverage and campaign mix can explain a shift. Verify the suggested campaign before changing strategy.

Campaign Contact and campaign-ranking exports require pending status, a saved subscribed status, a complete follow-up window and current local exclusions. The app rechecks local data before acting. Always verify current permission independently. Weekly and review exports remain analytical.

## Outreach settings in 1.22

Open Settings → Domain exclusions → Import CSV. Use a UTF-8 file up to 1 MB with a column named domain or one domain per line. Enter domains without URLs or email addresses. Import merges entries. Review and save to apply. Remove a line and save to unblock it. Keep this file private.

Exclusions apply to both audiences, including subdomains. They remove contacts from follow-up rankings before Top X, individual contact lists and recipient exports. Aggregate campaign metrics retain all activity. Exclusions are local to this database. Refresh other open tabs after changes. Domain names cannot verify a financial advisor’s role.

Homepage labels are estimates from URL paths, including root, home and common index pages. Ambiguous query links, redirects and tracking URLs can obscure the destination. The application does not visit these sites. All clicks still count toward rankings.

Customize the subject and body in Email templates. The first matching campaign template wins, falling back to the first template. Set Outlook as the Windows default for MAILTO. Contact opens a prefilled new draft. Missing placeholders or long messages prompt for editing first. Verify the recipient and permission, send from Outlook, then mark Contacted manually.

## Marketing and Operations in 1.22

Calendar opens beside recent campaigns on desktop. Choose 24 hours or 7 days above the list to set the follow-up window. Complete means a successful report started collecting activity at or after the window closed. Older snapshots show a saved time only or a prompt to check coverage. Refresh due means the window has ended and the activity pull started too early. Retry any incomplete refresh even when the earlier snapshot is still visible. Expand Custom dates & measures for date ranges. Settings lets you assign separate Mailchimp lists to Internal and External. Verify suggested matches before use. Sync still downloads all lists. Insights contains campaign graphs and longer-term reports.

Select a campaign dot or Follow up. Choose the first 24 hours or seven days after the actual send. Windows include weekends and exclude events at the end timestamp. Refresh the campaign after the window closes. Rankings use saved clicks, then distinct URLs, latest click and email. They ignore calendar click-date filters. Automated clicks are possible.

Top X applies before filtering statuses. Export pending CSV includes only pending contacts within that top X. Check subscription permissions before outreach. Contacted and Dismissed persist per campaign and email across both windows on this computer. Other PCs do not share these changes. Local data deletion removes them. Keep exported files private.

## Review and sync in 1.22

The first launch builds a local cache of campaign totals. Subsequent launches reuse it. Open Sync → Database & speed to see the time from browser navigation to the first paint of the full campaign list, including local reads. This excludes Python startup and Mailchimp sync. Recipient activity loads on demand for rankings, click dates and analysis.

Sync covers all audiences. Select one audience for reporting. The app remembers the last selected audience. Expand a sync log to scroll through sends, newest first (SGT). Undated entries appear last. Expand Rank recipients below the campaign list for combined rankings.

Insights → Run review reads a timestamped local snapshot. You can start a sync during a review or start a review while syncing. Rerun after sync to include new saves. One review can run at a time. Deletion waits for both tasks to finish before it can be requested successfully. Large reviews may temporarily increase SQLite WAL storage.

Use Campaign type performance → Compare → By send month to compare Singapore calendar months, newest first. Click-to-open is unique clickers divided by unique opens. Unsubscribe rate divides reported unsubscribes by deliveries and is unavailable if any contributing campaign lacks that count.

## Faster sync and loading

The first launch builds a local index and dashboard summaries from the existing database. Allow space for these derived records and SQLite sidecars. No Mailchimp reimport is needed. Later launches reuse them. Date sorting shows newest sends first. If your saved sort is Most clicks, choose Newest sent first once.

Use your usual sync window. All selected campaigns still refresh, even if totals look unchanged. The panel shows elapsed time, database checks, campaign saves, API attempts and retries. Expand **API timing by endpoint** to see where waiting occurs. Times overlap. For troubleshooting share only these numbers and endpoint labels. Campaign lists, database paths and failure details can contain private information.

## Test API locally

With an authorised account, select Connection, Use key, then Test API. The diagnostic reads the latest listed sent campaign and at most one row per supplementary endpoint. It does not sync campaigns, change Mailchimp records or save the samples. The result line contains only fixed endpoint labels and statuses. Share just that line for troubleshooting. Do not upload screenshots containing campaign data, keys, network traces, databases or exports. OK means the sampled fields were readable. It does not establish that every campaign will sync.

## Reader segments in 1.14

Select Insights → Run review → Readers. Select a segment count to filter, then search or export the filtered results. Counts are per audience before search. The table and CSV include the reason, saved status, activity days, campaign counts and sending opportunities. Windows use Singapore calendar days including today.

- Excluded or unknown status covers excluded recipients and anyone without a saved subscribed status, even with observed activity.
- Cold · review only is labelled Review inactivity in the data. It requires the six-month evidence described below.
- Dormant means the last observed activity was at least 90 days ago but within six months, with at least two sends in the past 90 days.
- Declining means active campaign count dropped by at least half from the previous 45 days to the latest 45 days. Both periods require at least two sends, and the previous period requires two active campaigns. Fewer sends can affect this count.
- Highly engaged requires activity across three or more distinct campaigns and three or more dates in the last 90 days, including activity within 30 days. Declining takes precedence.
- Active covers other recorded engagement in the last 90 days. Limited history is used where evidence for inactivity is inadequate. Coverage gaps block declining, dormant and cold classifications.

These are initial review thresholds. No records are modified. Verify source reports and current consent before any action.

## Analytics

- Campaign type performance compares lifetime unique opens and unique clickers divided by total deliveries. It groups selected sends by title and subject keywords. Precedence is webinar, commentary, bespoke, regular or normal notes, factsheets, then other. Inspect the source campaigns before making decisions.
- Insights → Run review scans saved recipient activity for the selected audience over six calendar months in Singapore, including weekends. Activity from older campaigns counts if retrieved. The review ignores date, keyword and campaign type filters. A large history can take time. No audience records are changed. Keep CSV exports local.
- Readers are grouped by email within each audience. Readers appear by latest activity first, then engagement. Review inactivity requires evidence of a send by the cutoff, sends in at least six different calendar months, enabled open tracking, saved subscribed status, no exclusion and no observed opens or clicks. Pending retries across any audience, incomplete recent sends or recent sends refreshed over seven days ago suppress this segment. Limited history gives the reasons. The app cannot verify that every campaign was imported or that tracking captured every read. A missing event cannot prove inactivity.
- Domain, country, time zone and Singapore send hour compare recipient–campaign pairs on recent complete sends without recorded bounces. Rates count each pair at most once per action. Mailchimp location estimates may be missing or inaccurate. A domain can represent many firms. The first sync involving an old audience cache reloads its member profiles once for location fields. Old saved campaigns remain unchanged until individually refreshed or included in a chosen window.
- Repeated links groups clicks by audience, email and URL, dropping utm_* and Mailchimp mc_cid/mc_eid parameters. Latest clicks appear first, then distinct days and click counts. Compare the source titles. No product is inferred automatically. Check for link scanners, redirects and administrative links before taking action.

## Sync controls

Sync runs on request. Week checks known sends whose seven-day window ended since the previous successful Week run began, looking back at most seven days of deadlines. On the first run it uses that same seven-day deadline limit. This can refresh a locally indexed campaign up to 14 days old when coverage is missing, early or pending. To discover previously unseen older campaigns or fill longer offline gaps, choose Month or All. Use Retry for outstanding IDs outside the window.

New sends from the last 168 hours download first, followed by recent 24-hour and seven-day checkpoints that need refreshing, in-scope retries, then remaining sends. Each group starts newest first. Parallel requests can finish in a different order. All campaigns in the chosen scope still refresh. The timer measures elapsed time from sync start to the first complete campaign saved. Open **View report** or a **View** button under Saved while other campaigns continue syncing. Check the audience on the opened report before acting.


| Control | What it retrieves |
| --- | --- |
| Sync 1 Week | Sends since the earlier of the fifth business day at midnight or 168 hours ago, plus bounded catch-up for known sends |
| Sync 1 Month | Same calculation using 22 business days |
| Sync All | All sent campaigns, including previously stored ones. Requires confirmation and may take hours |
| Retry Failed / Partial | Only IDs awaiting completion, including interrupted work and stored partial campaigns |
| Stop Sync | Stops scheduling work. Active HTTP requests may take up to their timeout to return |
| Refresh this campaign | One specific ID, including an older campaign |

Business days are Monday through Friday in Singapore (UTC+8). Today counts on weekdays. Weekends use the preceding Friday as the anchor. Public holidays count as weekdays. The interval includes weekend sends since the cutoff. A new installation, an upgrade and pending failures never implicitly select Sync All. If the initial listing itself fails or is stopped, repeat that window.

## Reading the reports

- Campaign dates show lifetime engagement for sends in range. Weekend sends appear on Friday. Click dates restrict activity to weekdays in the selected Singapore date range, including older sends. Delivered and open headline counts remain lifetime measures.
- In Insights, select a click week for the Monday–Friday recipient breakdown. The date range limits activity, independently of campaign send dates. Clear dates for full weeks. Counts group by lower-case email across the selected audiences, search and campaign type. Distinct links use exact URLs. Repeated events count. Weekly CSV includes all ranked rows even when the display stops at 500.
- Missing identities stay in the local snapshot when available and are excluded from personal rankings. Incomplete refreshes may leave a previous snapshot visible. Check sync warnings and each campaign's updated time. **Older campaigns can have newer clicks outside the latest sync window.**
- Open a campaign for the recipient ranking, clicked URLs, coverage, flow chart and link breakdown. The ranking CSV uses the visible top limit and filters. Weekly rankings include excluded contacts. Campaign follow-up exclusions include recorded bounces, unsubscribes, unavailable unsubscribe data and known non-subscribed statuses.
- Activity may include scanners. Raw clicks do not establish purchase intent, suitability or permission to contact. Cached subscription status can be stale or unknown. Verify consent independently. Review any draft in Outlook and select the shared sender manually.

## Confidentiality and development

Use only approved local storage. The database, local backups and CSV exports contain sensitive data and are unencrypted. Use one app instance per folder. The confirmed Delete local data action removes local reports, preferences, caches and templates. It does not securely erase files.

The **source repository is public**. Never upload keys, production data, exports, real screenshots, client details or logs. Keep production data out of Codex Cloud. Inspect the staged diff and new filenames before publishing. Update CHANGELOG.md for releases and push directly to `main`.

Run `python -m unittest discover -s tests -v`. For a larger synthetic check run `PYTHONPATH=. python tests/large_history.py` on Linux with at least 1.5 GB free. For browser tests install Playwright for Node and Chromium at `/usr/bin/chromium`, start `python app.py --no-browser` in an isolated checkout, then run each `node tests/browser_*.cjs` separately with APP_URL set to the printed URL. Browser fixtures intercept API requests.

For an unsigned portable EXE, run the Windows desktop build workflow on the desired branch. It runs Python tests first. A local Windows build uses `python -m pip install pyinstaller==6.11.1` then `pyinstaller --noconfirm --onefile --name Campaign-Insights --add-data "index.html;." app.py`. Test the extracted EXE in a separate writable folder.

See [architecture and release checks](ARCHITECTURE.md) and [change history](CHANGELOG.md).
