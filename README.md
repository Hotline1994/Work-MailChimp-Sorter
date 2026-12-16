# Campaign Insights 1.1.1

Internal beta for Windows. This local application reads Mailchimp Marketing API v3 reports. Python serves the browser interface on loopback and stores history in SQLite. It never sends email or changes audience records.

## Recover from SQLITE_READONLY

1. Close all application consoles. Keep the original folder as a backup. Copy the entire folder, including data and all database sidecars, into a new approved writable local folder. Avoid running inside a ZIP, Program Files, a network share or a synchronised directory.
2. Extract the 1.1.1 program files into that copy. Check Properties on campaigns.sqlite3 and any matching -wal and -shm files. If authorised, clear the Read-only attribute on the copied files. Never remove sidecars. Ask IT about folder write access if it remains blocked.
3. Run Check-Database.bat in the copy. This offline check needs no API key. It checks file access, opens the existing database, attempts a temporary settings insert and rolls it back. It displays the database path and counts. No permissions are changed. Stop if the count or location is unexpected.
4. Once the check passes, launch the copy, reconnect and choose **Retry Failed / Partial**. If the original attempt failed before recording the queue, repeat the intended small window. The check cannot guarantee that write access will persist.

## Install or upgrade from 1.0.3 or 1.1.0

1. Close the app and its console. Back up the **entire folder**, including data and any SQLite sidecar files, on authorised storage. Keep the backup separate.
2. Extract the ZIP. For an upgrade copy only `app.py`, `index.html` `Start-Mailchimp.bat` and `Check-Database.bat` into the original writable program folder. Leave `data` intact. For a first install put these four files together.
3. Install Python 3.12 or newer. Double-click `Start-Mailchimp.bat` or run `python app.py`. Keep the console open during use. No runtime dependencies are required.
4. Check the existing campaigns before syncing. If an existing database appears empty, close the app and verify its folder. Do not start a historical import to fix a path problem.
5. Open Connection and enter your key locally. This verifies the account and keeps the key in memory until exit. Start small with **Sync 1 Week**. Expand the database check and inspect partial or failed campaigns.

The database is `data/campaigns.sqlite3` beside the app or portable EXE. For older AppData installations, close the app and copy the complete database file set from the original application folder under `%LOCALAPPDATA%` into a new empty data folder. Never overwrite or merge databases. To roll back, reopen the separate 1.0.3 backup. Keep newer history separately.

## Sync controls

| Control | What it retrieves |
| --- | --- |
| Sync 1 Week | Campaigns sent since the start of the fifth most recent business day |
| Sync 1 Month | Same calculation using 22 business days |
| Sync All | All sent campaigns, including previously stored ones. Requires confirmation and may take hours |
| Retry Failed / Partial | Only IDs awaiting completion, including interrupted work and stored partial campaigns |
| Stop Sync | Stops scheduling work. Active HTTP requests may take up to their timeout to return |
| Refresh this campaign | One specific ID, including an older campaign |

Business days are Monday through Friday in Singapore (UTC+8). Today counts on weekdays. Weekends use the preceding Friday as the anchor. Public holidays count as weekdays. The interval includes weekend sends since the cutoff. A new installation, an upgrade and pending failures never implicitly select Sync All. If the initial listing itself fails or is stopped, repeat that window.

## Reading the reports

- Campaign dates show lifetime engagement for sends in range. Weekend sends appear on Friday. Click dates restrict activity to weekdays in the selected Singapore date range, including older sends. Delivered and open headline counts remain lifetime measures.
- In Analytics, select a click week for the Monday–Friday recipient breakdown. The date range limits activity, independently of campaign send dates. Clear dates for full weeks. Counts group by lower-case email across the selected audiences, search and campaign type. Distinct links use exact URLs. Repeated events count. Weekly CSV includes all ranked rows even when the display stops at 500.
- Missing identities stay in the local snapshot when available and are excluded from personal rankings. Incomplete refreshes may leave a previous snapshot visible. Check sync warnings and each campaign's updated time. **Older campaigns can have newer clicks outside the latest sync window.**
- Open a campaign for the recipient ranking, clicked URLs, coverage, flow chart and link breakdown. The ranking CSV uses the visible top limit and filters. Weekly rankings include excluded contacts. Campaign follow-up exclusions include recorded bounces, unsubscribes, unavailable unsubscribe data and known non-subscribed statuses.
- Activity may include scanners. Raw clicks do not establish purchase intent, suitability or permission to contact. Cached subscription status can be stale or unknown. Verify consent independently. Review any draft in Outlook and select the shared sender manually.

## Confidentiality and development

Use only approved local storage. The database, local backups and CSV exports contain sensitive data and are unencrypted. Use one app instance per folder. The confirmed Delete local data action removes local reports, preferences, caches and templates. It does not securely erase files.

The **source repository is public**. Never upload keys, production data, exports, real screenshots, client details or logs. Develop in a Codex Cloud branch using synthetic fixtures and a fresh empty data directory. Inspect the staged diff and new filenames before publishing. Keep main stable, review changes on the beta branch, update CHANGELOG.md and test before merging.

Run `python -m unittest discover -s tests -v`. For a larger synthetic check run `PYTHONPATH=. python tests/large_history.py` on Linux with at least 1.5 GB free. For browser tests install Playwright for Node and Chromium at `/usr/bin/chromium`, start `python app.py --no-browser` in an isolated checkout, then run each `node tests/browser_*.cjs` separately with APP_URL set to the printed URL. Browser fixtures intercept API requests.

For an unsigned portable EXE, run the Windows desktop build workflow on the desired branch. It runs Python tests first. A local Windows build uses `python -m pip install pyinstaller==6.11.1` then `pyinstaller --noconfirm --onefile --name Campaign-Insights --add-data "index.html;." app.py`. Test the extracted EXE in a separate writable folder.

See [architecture and beta checks](ARCHITECTURE.md) and [change history](CHANGELOG.md).
