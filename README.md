# Campaign Insights
Windows local application: Python serves the HTML UI on loopback; SQLite stores data in `data/campaigns.sqlite3` beside the program. No hosted backend. API key stays in memory and must be re-entered on restart. Mailchimp data stays locally until deleted (not encrypted at rest).

## Run
Put `Start-Mailchimp.bat`, `app.py`, and `index.html` in the same folder (extract ZIP downloads first). Install Python 3.12 or newer, then double-click `Start-Mailchimp.bat`. Alternatively, run `python app.py`. The default browser opens the local UI. Keep the console open; close it to stop. Enter a Mailchimp API key and click Sync campaigns. No additional runtime packages required.

## Data location
Campaigns and saved templates are stored in `data/campaigns.sqlite3` beside `app.py` (or beside the packaged EXE). The data folder is created automatically. Use a writable folder such as Documents, not Program Files. Close the app before moving or backing up the entire folder. Deleting the folder also deletes its data. The API key is never saved.

If you used the earlier AppData version, close it first. Copy `%LOCALAPPDATA%\Campaign Insights\campaigns.sqlite3` into this program's `data` folder before launching. Do not overwrite an existing database: back it up first and choose which database to keep; this does not merge databases. The old AppData copy is left untouched. When upgrading, replace only program files and keep `data`.

## Windows download/build
Run the **Windows desktop build** GitHub Actions workflow and download its artifact; extract and run `Campaign-Insights.exe`. This is a portable executable, not an installer. Builds are unsigned. To build yourself on Windows: `python -m pip install pyinstaller==6.11.1`, then `pyinstaller --noconfirm --onefile --name Campaign-Insights --add-data "index.html;." app.py`. Windows execution must be validated on Windows.

## Behavior
- Initial sync imports all sent campaigns and their paginated reports, link statistics, recipient activity and campaign unsubscribes. Entering the API key starts sync automatically. Later syncs refresh campaigns sent during the last 14 Monday–Friday business days in Singapore time, including the current reporting day. Weekend launches use Friday as the current reporting day; weekend sends remain included. Public holidays count as weekdays. A selected old campaign can be refreshed independently. Successfully imported campaigns survive interrupted syncs. Three concurrent campaign workers save results independently as they finish. Network interruptions, timeouts, throttling and server errors receive up to five attempts. Failed campaigns do not discard successful ones. Retrying an incomplete initial import skips already saved campaigns; normal recent-campaign refreshes resume after the initial import completes.
- The reporting-week selector groups campaigns by their send week; weekend sends belong to the preceding Friday. Audience selector uses actual Mailchimp audience IDs/names, keeping Internal, External and other audiences separate.
- Recipients ranked by total recorded click events; top 10 eligible recipients. Ties use email order. Names are imported from audience member profiles when available. Reports can include bot activity. No revenue tracking.
- Weekly recorded events use Singapore time, Monday–Friday reporting with weekend events assigned to Friday. Raw timestamps remain unchanged.
- Campaign reports include an interactive recipient-level Sankey: recorded bounces, no recorded bounce, recorded/no recorded opens, and clicked/no recorded clicks. Missing records and differences against report totals appear in the coverage panel. No recorded bounce is not proof of delivery. Select a flow or a ranked link bar to filter recipients, including zero-click recipients; eligibility exclusions still apply. Link bars switch between total clicks and unique clickers. Use All campaigns to return to the newest-first overview.
- Templates support name, campaign, email, link and date placeholders. Editable title/subject matching rules select campaign-type templates (first matching rule wins, otherwise the first template). Outlook mailto drafts fill recipient, subject and body. Select the shared sender manually in new Outlook; configure Outlook as Windows default email app. Nothing is automatically sent. Campaign unsubscribe/bounce exclusions are not a substitute for checking current consent.
- Delete local data removes imported reports and templates, and clears the in-memory key. It is not forensic secure erasure.

## Tests
`python -m unittest discover -s tests -v`. Live Mailchimp verification requires a real key entered locally; no credentials belong in source control.

## Overview charts and follow-up workspace
- Weekly charts compare lifetime unique open/click rates for campaigns grouped by Singapore send week. Rates are weighted by delivered counts; zero deliveries display N/A. Select a week for campaign names and exact counts. These are not within-week activity rates.
- The click heatmap groups recorded click events into four-hour Singapore time bands. Saturday and Sunday count toward Friday at the same time of day. Select a cell for campaign contributions. Both charts follow the audience and campaign search, across all pages.
- Campaign lists have 10/25/50-row pagination and sticky table headers. Audience, search, sorting and page-size preferences are stored in SQLite and survive restarts.
- Follow-up opens a side panel with clicked URLs, click counts, latest activity and an editable draft. Opening Outlook still requires selecting the shared sender manually.
- Sync progress shows saved, downloading, queued and failed campaigns, failure details, and the last attempt time. Finished sync history persists in SQLite.

Browser regression tests: install Playwright separately for development, run the app with `python app.py --no-browser`, and set APP_URL to the printed local URL when running `node tests/browser_features.cjs`  , `node tests/browser_graphs.cjs`, and `node tests/browser_weekly.cjs`. Tests intercept Mailchimp data with synthetic fixtures; they do not validate live account access.

Bespoke Structured Note follow-ups use an editable template with `{{first_name}}`. Greetings use Mailchimp FNAME, falling back to LNAME. If both are missing (including older cached records), the draft displays `[Recipient name]`, which must be replaced before opening Outlook. Refresh the campaign to fetch names. Existing saved templates are preserved; their greetings can use `{{first_name}}`. Select your preferred sender as the sender in Outlook.

Dashboard navigation: Campaigns shows shared audience/week/search filters and campaign comparisons; Analytics shows weekly rates and click timing. Campaign reports put the top 10 recipients first, followed by detailed engagement charts. Connection and Email templates are available from the sidebar.

## Calendar and range rankings
Select two calendar dates in either order, enter From/To dates, or select W1/W2/etc. for a complete Monday–Friday business week. Cross-month weeks stay together. Last 7 working days includes the current reporting day; weekend days map to Friday in Singapore time. Automatic sync remains 14 business days.

Campaign-date mode (default) selects sends in the range and ranks lifetime clicks. Click-date mode selects recorded click events in the range, including events on older stored campaigns; it cannot discover events not yet synced. Refresh individual older campaigns to update them. Delivery and unique-open totals remain lifetime figures and are labeled accordingly.

Dots represent campaign sends and open individual reports. Titles containing bespoke map to Bespoke Structured Notes; other titles containing structured note or regular map to Regular Structured Notes; remaining titles map to Other. The audience/type filters apply to combined and individual results. Combined rankings merge email addresses case-insensitively and sum eligible campaign clicks; campaign contribution buttons open individual reports for drafting. Top X defaults to 10. Campaigns sort earliest first.
