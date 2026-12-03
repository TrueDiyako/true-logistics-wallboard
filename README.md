# True · Logistics wallboard

A rotating TV wallboard (5 minutes per dashboard) that updates itself:

| # | Dashboard | Data | Refresh |
|---|-----------|------|---------|
| 1 | How are we doing: OTIF, short picks, response time, credit notes | TraceLink, Outlook (Graph), e-conomic | nightly |
| 2 | What needs doing now: waiting emails, due-not-ready, credits to check, best/worst customers | all | hourly (customers/credits nightly) |
| 3 | Order pipeline: registered → delivery order → out for delivery → delivered / ready for invoicing, with pick, delivery-note and invoice checks (jobs/pipeline.py) | TraceLink, Dachser (Hannover + Landskrona), e-conomic drafts | every DACHSER_EVERY_MIN minutes |
| 4 | Biggest open orders by revenue | TraceLink, e-conomic, Dachser | hourly |
| 5 | Production plan: this week on Laudenberg and Bossar, and which orders it covers | Drive plan, TraceLink | hourly |

```
GitHub Actions (schedule) --> jobs/*.py --> Upstash Redis --> Vercel page (/api/data) --> TV
```

Nothing runs on anyone's PC. If a source fails, the TV shows a red banner naming it,
the last good data stays on screen, and GitHub e-mails the repository owner.

## One-time setup (about 20 minutes)

1. **GitHub**: create a private repository, push this folder to it.
2. **Vercel**: *Add New -> Project*, import the repository (framework: Next.js, root: `/`).
3. **Redis**: in the Vercel project, *Storage -> Create -> Upstash for Redis* and connect it
   to the project. Vercel adds `KV_REST_API_URL` and `KV_REST_API_TOKEN` itself. Redeploy once.
4. **GitHub secrets** (*Settings -> Secrets and variables -> Actions -> New repository secret*):

   | Secret | Where it comes from |
   |--------|---------------------|
   | `TRACELINK_TOKEN` | TraceLink API token |
   | `TENANT_ID`, `CLIENT_ID`, `CLIENT_SECRET` | the Microsoft Graph app (needs application permission `Mail.Read`) |
   | `APP_SECRET_TOKEN`, `AGREEMENT_GRANT_TOKEN` | e-conomic API tokens |
   | `DACHSER_API_KEY` | Dachser API key **subscribed to Track & Trace (shipmentstatus)** |
   | `KV_REST_API_URL`, `KV_REST_API_TOKEN` | copy from Vercel -> Storage -> your Redis -> `.env.local` tab |

   Under the *Variables* tab add `GRAPH_SECRET_EXPIRES` = the client secret's expiry date
   (`YYYY-MM-DD`). The TV warns 30 days before it runs out.
5. **First run**: *Actions -> nightly-kpis -> Run workflow*, then *live-orders -> Run workflow*.
   Nightly takes ~15 min the first time (it reads 3 months of TraceLink orders), a few minutes after that.
6. **TV**: open the Vercel URL in the TV browser, full screen. `?d=3` pins one dashboard (for testing).

## Schedule (cron-job.org starts the jobs; GitHub free plan: 2,000 minutes/month)

GitHub's own schedule delays or drops runs, so cron-job.org (free) presses "Run workflow":
- **live-orders**: every 30 minutes 07:00-16:30, Monday-Friday (~1,320 min/month)
- **nightly-kpis**: 06:15 Monday-Friday (~180 min/month). GitHub keeps a backup schedule
  at ~07:20 that skips itself in seconds when the 06:15 run already succeeded.
`live.yml` has no GitHub schedule, so nothing runs twice. Check the usage now and then:
GitHub -> Settings -> Billing and plans -> Usage (Actions minutes).

Setup:
1. GitHub -> your avatar -> Settings -> Developer settings -> Personal access tokens ->
   **Fine-grained tokens -> Generate new token**. Name `wallboard-trigger`, expiry 1 year,
   Repository access: **Only select repositories -> true-logistics-wallboard**,
   Permissions -> Repository -> **Actions: Read and write**. Copy the token.
2. cron-job.org (free account) -> **Create cronjob**, twice:

   | | live-orders | nightly-kpis |
   |---|---|---|
   | URL (`.../actions/workflows/<file>/dispatches`) | `https://api.github.com/repos/TrueDiyako/true-logistics-wallboard/actions/workflows/live.yml/dispatches` | same, with `nightly.yml` |
   | Schedule (time zone Europe/Copenhagen) | Custom: minutes 0 and 30, hours 7-16, Mon-Fri | Custom: minute 15, hour 6, Mon-Fri |

   Both: Advanced -> request method **POST**, request body `{"ref":"main"}`, headers
   `Authorization: Bearer <token>`, `Accept: application/vnd.github+json`,
   `X-GitHub-Api-Version: 2022-11-28`. Save, then "Test run": the answer must be **204** and
   a "Manually run" appears under Actions within a minute.
3. Renew the token before it expires (cron-job.org mails you when calls start failing).

## Recurring maintenance

- **Microsoft Graph client secret**: renew before it expires (max 24 months) and update the
  `CLIENT_SECRET` secret and `GRAPH_SECRET_EXPIRES` variable. The TV warns 30 days ahead.
- Everything else is automatic. The `keepalive` workflow commits a heartbeat every 3 weeks
  so GitHub never pauses the schedules.

## Definitions (agreed)

- **OTIF**: on time = TraceLink delivery date never moved later than the customer's requested
  date in the original e-conomic order; in full = picked equals ordered per flavour (same flavour on
  another label counts as in full; private label, other flavours, removed lines are short).
  Internal customers (2, 1128, 1129, 3019, 1364), backorders and cancelled orders are out.
  Filled displays picked as loose packs count as in full.
- **Short picks**: per shipped order, the share of its ordered cases not picked (per flavour; swaps and
  bag/case differences are not shorts; removed lines are). The line is the weekly average of orders;
  second headline = % of orders with at least one short line.
- **OTIF ranking** groups e-conomic name variants per company (HELSAM A/S + Helsam Helsingør). Orders
  placed in bags (Matas, Heinemann: ordered = 12 x picked) count as in full.
- **Response time**: first team reply to a new customer email sent to order@/wholesale@, in
  business days (Mon-Fri 08-16). Automated senders, partners (Stiller, carriers), finance and
  QA topics are out. Panel: % answered within 1 business day (headline + weekly trend), the last 4
  complete weeks split into answer-time bands, and the share of no-reply mails that were orders
  already entered in TraceLink (processed but never confirmed).
- **Credit notes**: credit notes / invoices, internal customers out. "Credits to check" =
  invoices credited more than their own amount.
- Graphs end at the last complete week (the running week would look worse than it is).
- **Dashboard 3**: start date within 14 days (overdue up to 60 days, red); "Shipped - not closed"
  = shipped, still unlocked, start date within the last 2 months. "Pakning" and "-- none --" are
  shown under "Not ready".
- **Dashboard 3 cards** show customer, TraceLink order number and the customer's order number
  (the TraceLink order name).
- **Dashboard 1, AI adoption**: uses of the Claude skills tracelink-order-closeout, internal-purchase
  and process-weclapp-order per ISO week from week 42 2026, counted from the log files in Google Drive
  "Internal operations / Claude logs" (one file per use; the file owner is the colleague). Read hourly
  with a Google service account: secret `GOOGLE_SERVICE_ACCOUNT_JSON`, and the folder shared with the
  service account's e-mail as Viewer. Without the secret the panel says "not connected yet".
- **Emails waiting / answered without order@ in copy** count from 12 Oct 2026 (clean slate after the
  team was told to copy order@).
- **Dashboard 5 actuals**: past days show what was produced, from the TraceLink production orders
  named after the best-before date (production date + 18 months, e.g. "12/04-28 (US)"), output line
  quantity. Until those are registered (next day, no fixed time) a past day shows its plan as
  "awaiting registration". Reservations covered by produced goods show red "pending picking"; orders already picked from
  that day's batch stay on the card in green ("picked"; closed orders as "other orders"), and "Not yet
  allocated" is what is actually left on the batch (unit_back_f) minus the open reservations.
- **Navigation**: tabs at the top (click a page name), ‹ › arrows, ❚❚ pause; arrow keys, 1-5 and space
  also work. Choosing a page by hand holds the rotation for 10 minutes.
- **Dashboard 2, weclapp orders not in TraceLink**: weclapp sales orders created from 6 Oct 2026
  (not cancelled, not the test customer) whose customer PO has no TraceLink order of True Company
  GmbH (1364). TraceLink is searched by "customer | PO" names and by POs listed in batch-order
  descriptions; exact PO first, then a shortened PO ("Order 2" for "Order 2 - Hammer Fitness
  Shop"); one TraceLink entry matches one weclapp order. Refreshed hourly. Needs the GitHub secret
  `WECLAPP_TOKEN`. (The OTIF best/worst customer ranking is still computed nightly into `lk:kpi`
  -> `customers`, just not shown.)
- **Dashboard 2, Picked by Dachser, not in TraceLink**: every open TraceLink sales order (all customers;
  internal customers skipped except True Company GmbH) that still has reservations is checked for a
  Dachser delivery note (eLogistics warehouse API) - Dachser cannot list delivery notes without a
  reference, so the check runs from the TraceLink side. Reference = the PO: after "|" for GmbH orders
  ("<Customer> | <PO>"), otherwise the order name; "EB56 - Truck 46" is also tried as "EB56". A PO on
  one Dachser order always matches; a PO on several is matched on the closest delivery date (max 3
  days), otherwise shown as "check PO". About one call per order, so the check runs every
  `DACHSER_EVERY_MIN` minutes (repository variable, default 60); runs in between reuse the result.
  Secrets `DACHSER_NOTES_KEY`, `DACHSER_STATUS_KEY`. Local test: `jobs/dachser_notes_check.py`.
- **Dashboard 4, transport**: Dachser Track & Trace on four accounts (secrets DACHSER_TT_47379200,
  _72695099, _47133021, _47222882), by TraceLink order number then customer PO, booking within -21..+14
  days of the start date. Cancelled bookings are ignored; the status is the furthest event (Delivered >
  In transit > Booked; 'K' info events and 'No status available' = booked). "Booked · collection <date>"
  uses Dachser's shipmentDate = the planned collection date (the time a booking was created is not
  available from Dachser). Red "Book now" = not booked and start within 2 working days
  (BOOK_AHEAD_WORKDAYS per customer); none for EX_WORKS customers (Real Food Distributors) or orders
  Dachser's Hannover warehouse holds (Dachser books those). Repository variable BOOKING_WARNING = 0
  switches the warning off.
- **Dashboard 4**: open orders, start date today or later, top 20 by current e-conomic value, plus their
  share of all open order value. Delivery = current TraceLink delivery date. Transport = Dachser Track &
  Trace (shipmenthistory): looked up by TraceLink order number (Glostrup bookings) and customer order
  (Hannover bookings) with every key: `DACHSER_API_KEY` (Hannover), `DACHSER_API_KEY_DK` (+ `_DK2`, `_DK3`
  for further Danish logins). States: Not booked / Booked / In transit / Delivered.
  Red "Book now" when not booked 2 working days before the start date: switch on with the repository
  variable `BOOKING_WARNING = 1` once all Danish Dachser logins are visible.
- **Dashboard 5**: plan from "Production plan and Data.xlsx" (Drive, shared by link; comment columns are
  not read). Bags / 12 = cases. Article = language prefix (60 DE/NL, 62 CZ/SK, 63 EN/DK, 64 AU/NZ,
  66 US, 67 CA) + flavour code. New production covers open reservations by start date across both lines;
  current stock is ignored; shipped and internal orders are skipped.
- **Dachser checks**: `jobs/dachser_probe.py` (key check, or `python dachser_probe.py <reference>`) and
  `jobs/dachser_backtest.py` (90 days of bookings), plus the manual GitHub workflow "dachser-probe".
  Picked = picked units / ordered units. Transport = order number found in Dachser track & trace
  (sent via eLogistics); everything else shows "Not booked" (incl. ex-works).

## Customer owners (dashboard 2)

`jobs/customer_owners.csv` maps a sender's e-mail domain to the customer and the responsible
person (from the "Customer - Responsible" list), plus `confirm_required`:
`no` = this customer's mails don't expect an answer (e.g. Helsam POs) and stay out of the KPI.
Add a line for every new customer domain (`domain;customer;responsible;confirm_required`), commit,
and the next run uses it. Senders with no line show as "Unassigned".

**Replies in a new thread** (new subject, possibly to a sister domain of the same
customer, e.g. humblegroup.com for a PO from humblegroupusa.com) count when the team mail
goes to the same company (customer list, else domain) and either mentions the PO/order
reference of the customer's mail in its subject or opening text (within 10 days), or is
sent within 1 business day of it (any subject). Customers marked `confirm_required = no`
(Helsam, Coop, Green Sales) stay out of the KPI.

**Credits to check** = chains of invoices and credit notes (same customer and heading or
order reference) whose total balance is negative. A heading that was invoiced, credited and
re-invoiced several times but nets positive (EUROBRANDS EB51) still counts in the credit KPI
but is not "to check".

**Replies without order@ in copy.** Only order@ is read - no personal mailboxes, no extra IT
permissions. When someone replies from their own mailbox without copying order@, the customer's
follow-up usually shows it: it is addressed to that person and/or quotes their reply
("From: frederikke@truecompany.com ... Sent: 30 September 11:51"). Such waits count as answered
(at the quoted reply time when available) and are reported separately as
"answered without order@ in copy", per person, on dashboard 1 - so the team can see the habit.
Replies the customer never responds to stay invisible. `TEAM_REPLY_MAILBOXES` can optionally read
people's Sent Items too (off by default).

## Changing things

- Rotation (5 dashboards, 5 minutes each), layouts, panels: `components/dashboards.tsx` (`DASHBOARDS`). A new dashboard is one
  entry with its own grid layout.
- Rules and thresholds: constants at the top of `jobs/live.py`, `jobs/nightly.py` and the extractors.
- Run all tests: `cd jobs && for t in test_*.py; do python $t || exit 1; done`

## Credit notes per logistics owner (dashboard 1)
Three lines: per week, credit notes on the customers of Valentina, Frederikke and Andreas divided by
invoices to those customers. Customer -> owner via the customer's invoice e-mail in e-conomic and
jobs/customer_owners.csv. Second headline: of the credit notes since week 41 (5 Oct 2026), the share
whose TraceLink order was NOT closed out with the tracelink-order-closeout skill (100% = none were).
A credit note's order = its "Order no. #" reference, the order numbers of the invoices it belongs
with, or its heading (customer PO) looked up in TraceLink. Nightly job; needs GOOGLE_SERVICE_ACCOUNT_JSON.

## Vercel build rule (vercel.json)
The site is only rebuilt when something outside `jobs/` changed since the LAST DEPLOYED commit
(Vercel's VERCEL_GIT_PREVIOUS_SHA); if that commit is unknown it always builds. (Until 26 Oct the
rule compared with the previous commit only, so a merge commit could skip page changes.)

## OTIF on volume (dashboard 1)
Since 3 Nov 2026 the OTIF panel is on a volume basis (cases), per week of the requested date:
in full = cases delivered / cases ordered (per flavour, capped at what was ordered, label variants of
a flavour combined, bags -> cases; an order that hasn't shipped has delivered 0); on time = cases on
on-time orders / cases ordered; OTIF = cases delivered on on-time orders / cases ordered. The
order-based figures stay in the payload as *_orders_pct.

## Removing a waiting email by hand (dashboard 2)
The "x" on "Emails waiting over 1 day" stores the email's key (sender|minute received, UTC) in the
Redis hash lk:dismissed via /api/dismiss (POST; DELETE = Undo, offered for 10 seconds). The page hides
it at once; the jobs count it as answered at the moment of the click (replied_via "removed on
dashboard"). Anyone with the dashboard link can do this, also on the TV.

## Credit notes: stacked by order-closeout skill (dashboard 1)
One bar per week = % of invoices credited that week. From week 41 the bar is split: credit notes on
orders closed out with the tracelink-order-closeout skill is stacked in green;
together they make the week's total.
Nightly job (split_by_skill), from the same credit note -> order -> closeout-log matching as the
"not using order-closeout skill" headline.

## Credit-notes panel layout (10 Nov 2026)
No headline figures and no y-axis: every column carries its % label; split columns (from week 41) label
the red and green parts (beside the bar when a part is too thin). The chart draws to the panel's
actual shape (StackedTotals fill). Clicking a column opens that week's credit notes (nightly week_notes:
credit note, date, customer, customer order, TraceLink order, and from week 41 "used"/"not used").
The top bar shows the ISO week ("WK46") before the date on every page.

## Dachser warehouses: Landskrona and Hannover (1 Dec 2026)
TraceLink statuses "Landskrona Warehouse" / "Hannover Warehouse" count as "Ready for warehouse"
(column_of) and carry a warehouse tag (warehouse_of) on Order status, Biggest orders and the
"Picked by Dachser" panel. Production counts reservations on every open, unshipped order whatever its
status. Landskrona = Dachser customer no. 47706003: secrets DACHSER_TT_47706003 (Track & Trace) and
DACHSER_LANDSKRONA_KEY (delivery notes + delivery-order status; orders with status "Landskrona
Warehouse" are checked there, until the key is set they are checked against Hannover).
