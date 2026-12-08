# Restaurant Scout

A local app (run `Restaurant Scout.command`, served by `app.py` on localhost) with four bots that hand work to each other:

1. **Scanner** (`scanner/`): finds restaurants in a radius (Google Places API (New), OpenStreetMap), checks each one's
   web presence against a 23-point checklist plus listing checks, and saves `reports/<scan>/leads.json`.
2. **Site builder** (`builder/`): you pick leads after a scan; it builds a site per restaurant in
   `reports/<scan>/sites/<slug>/` with `build.json` (before/after scores, changes and why) and `report.html`.
   The overview of every built site is `/reports/sites.html`.
3. **Email drafter** (`mailer/`): drafts an outreach email per built site from `build.json` and `playbook.md`.
   Each email is tailored to that restaurant (its reviews, dishes, story, style and the changes made), written by
   Claude when an Anthropic key is set, otherwise by a template. Saves `email.json` next to `build.json` (first draft
   kept beside your edits). You review and send it yourself. **Sender details come first**: drafting (one, "Draft all"
   or a bot's proposal) is refused until your name, business name and mailing address are in Settings (playbook +
   CAN-SPAM); the Plan shows a Settings task and the banner "Add your name and mailing address in Settings, then
   draft". Drafts written with blanks are flagged, and "Redraft all with blanks" (Scout City → Emails drafted)
   re-runs only those, keeping any To address you typed.
4. **Planner** (`planner/`): the Plan tab. Today's to-dos across all scans (meetings to prep, replies, follow-ups due
   after 5 days, emails to send or draft, best leads to build), the pipeline counts, and meetings with a calendar
   invite (.ics) carrying the Google Meet link and prep notes. Calls are 15-minute Google Meets (or a phone call if the owner prefers). Restaurants book through the booking link in the email;
   times agreed by reply are logged here. "Draft all emails" drafts one for every built site without one (drafts only).

## Scout City (`team/`, `/city`)

The owner is the boss; the bots live in a city they can walk around (`ui/city.html`, `city.js`, `city.css`):
Manager (City Hall), Scout (Radar Tower), Builder (Design Studio), Writer (Post Office), Planner (Clock Tower),
and Your HQ (today's plan and The Scout City Daily).
- `team/activity.py`: the live feed; every bot logs what it does to `reports/team/activity.jsonl`.
- `team/metrics.py`: real numbers from scans, builds, emails, your edits and outcomes.
- `team/quality.py`: the Manager's quality bar (emails: blanks, no opt-out, too long, price, hype, no Google Meet/call ask,
  doesn't name the restaurant, near-duplicates; sites: below 85/100, barely better than the old site, no photos or
  reviews; blocked leads, overdue follow-ups). Grades each bot A–F.
- `team/meeting.py`: meetings chaired by the Manager (Claude with a key, rule-based without). Proposals go to the
  ideas board; the boss approves or rejects. An approved idea becomes a task to paste into Claude Code. Nothing in
  the code changes on its own.
- `team/reports.py`: daily reports per bot (did, numbers, issues, next) plus the Manager's briefing.
  Saved in `reports/team/daily/<date>.json`.
- `team/memos.py`: memos from the boss (Your HQ → Memos to the team). Every bot reads the latest memos before each
  chat and meeting; newer memos override older ones.
- `team/chat.py`: talk to any bot. They read real data through tools and can only *propose* actions (scan, build,
  draft, book, meeting) as cards the boss approves.

## Preview links (`mailer/publish.py`)

With a Netlify token (Settings → Preview links), drafting an email publishes that restaurant's preview to one Netlify
site and links it in the email. Unguessable paths, noindex everywhere, robots.txt disallows all; only index.html and
images are uploaded (never build.json, email.json or report.html). Rebuilt sites republish; "not interested" or
unsubscribe takes the preview down. Registry: `reports/previews.json`.

## Finding their email (`mailer/contacts.py`)

Standard on every build and every draft (and the "Find their email" button in the Emails drafted panel and the
scanner app): look for the owner's or restaurant's email in what the build found, their own site (home, contact,
about pages), link-in-bio and ordering pages, then a Brave search (snippets, plus top results that show their name
and phone or address), including `site:instagram.com` / `site:yelp.com` searches whose result snippets often show the
bio or business email (only the search results are read; those sites are never opened). Every draft without an
address searches again. Platform, template and no-reply addresses are dropped; an address at their own domain or
next to "owner"/"chef" ranks first. Unclear matches are flagged "double-check". **When no email turns up, say so and
note how to reach them instead** (phone number, contact form, Instagram DM) in the draft, the Plan task and the
site's to-do list, with a marker next to the restaurant ("No email: phone only", "No email: call or DM",
"Email to double-check") in the Plan, Scout City and the scanner app. Typing an address clears it. Never open Instagram, Facebook, Yelp or Tock to look.

## Gmail and Google Calendar (`mailer/google.py`, `mailer/inbox.py`)

The owner signs in once (Settings → Google account) with their own Google Cloud OAuth client (Desktop app). Tokens
live only in `.env`. Gmail access is **read-only** and only searches mail to and from restaurants we emailed.
- Every 10 minutes (and "Check replies now" in the Plan tab): finds the sent email in Sent Mail (marks it sent),
  bounces, and replies (their address, or their own domain unless it's a free-mail domain). Each reply is classified
  (Claude with a key, rules without): interested, time proposed, question, not interested, unsubscribe, auto-reply.
- **Unsubscribe or "no thanks" closes the lead**; unsubscribe also sets `do_not_contact` (no follow-ups, ever).
- A proposed time that's free on the calendar is pencilled in (`needs_confirm`) and put on Google Calendar with its own
  Meet link. **No invite goes to the restaurant** unless the owner ticks it when booking.
- Everything else becomes a Plan task with a drafted answer (open times between lunch and dinner, Meet link). The owner
  copies it, replies in Gmail and presses Send. When their answer shows up in the thread, the task clears.
- Calendar changes flow back: a moved event moves the meeting, a deleted one reopens the lead.
- The Manager flags replies waiting 4h+/24h+, unconfirmed times, bounces, and an opt-out that wasn't closed.
- Meetings: the boss can speak up in the meeting room. The team answers; a requested change becomes an approved idea,
  and a standing instruction becomes a memo.

`playbook.md` holds the sales side (pricing, pitch, email rules). Read it before changing anything customer-facing.

## Rules (decided with the owner; don't undo them without asking)

### Leads
- **No chains or franchises.** `scanner/chains.py`: brand-name list (anchored at the start of the name), store-finder or
  location URLs, a US domain of an overseas brand, hotel-chain restaurants, and franchise wording or many location pages
  on their own site. Saved scans are filtered again on load (`drop_franchises`). If one slips through, add it to `KNOWN`.
- **Check whether they already have their own site**, not just what Google/Yelp/OSM list (`scanner/findsite.py`):
  try likely domains (free), plus a Brave web search if `BRAVE_SEARCH_API_KEY` is set. A page counts as theirs
  only if it shows their name plus their phone, street address, or an email at the site's own domain.
- **Directory pages are not their site** (e.g. `name.hey-restaurants.com`, `name.restaurants-us.com`, restaurantji,
  restaurantguru). They copy the restaurant's phone and address, so a phone match alone proves nothing. Status
  `directory_site`: still graded on the full checklist (don't rule them out), counted as a no-site lead.
- **Ordering and booking platforms are not a custom site**: Tock, SkyTab, MealKeyway, CloverOnline, Toast, ChowNow
  and others (`ORDERING_HOSTS` in `scanner/audit.py`).

### Building sites
- Reference look: https://christophercheng009-dot.github.io/unrealpoke/
- **Match the restaurant**: colors from the logo and their own photos (owner photos count more; dim photos give a dark site).
- **Redesigns keep their color palette and fonts**, but only when the old site is a real custom site. Never take
  colors or fonts from Tock, an ordering platform or a directory page.
- **Different layouts** by kind of place: bold, editorial, cozy, market (`choose_layout` in `builder/build.py`).
  The owner can override it per lead.
- **Dig for links**: Google listing, their site's subpages, link-in-bio pages, and links the owner pastes
  (e.g. Yelp → Instagram → a Tock booking link). "Book a Table" comes first for places that take bookings and not takeaway.
- **Find the menu before asking the owner** (`builder/research.py`): their site's links, footer, embedded menu
  widgets and PDFs ("Dinner", "Drinks"), pages full of prices, common paths like /menu, their ordering page (Square,
  Toast, MealKeyway...: it lists the menu), then a Brave search. A third-party menu site (allmenus, menupages) is
  only a fallback and is flagged for the owner to confirm.
- **Branding**: use their logo (their site, else their ordering or link-in-bio page). With none, the header shows a
  monogram badge in their accent color that matches the tab icon, and the to-do list asks for the real logo.
- **Feature the logo and get the small details right** (`builder/logo.py`): a logo the owner uploads per lead
  ("Their logo") wins over one we found. A white background is made transparent and margins trimmed; round badge
  logos stay round. With a logo, the site shows it big above the headline, in the header, as the tab icon and as a seal
  in the footer, and the palette comes from it. "Brand notes" per lead hold details to respect (e.g. Nest Teahouse:
  the joined "TT" in NEST is their signature mark: never redraw or retype the logo, always use the real image).
- Keep text readable: contrast-checked colors (`builder/palette.py`).

### Never
- Don't scrape Instagram, Yelp, Tock or Facebook, and don't get around bot walls or captchas. Mark them "check by hand".
- Don't use the Yelp API (too expensive). Don't use Google Custom Search (closed to new customers).
- Never commit keys. Keys live only in `.env` (gitignored): `GOOGLE_PLACES_API_KEY`, `BRAVE_SEARCH_API_KEY`,
  `ANTHROPIC_API_KEY`, `NETLIFY_TOKEN`, `GOOGLE_OAUTH_CLIENT_SECRET`, `GOOGLE_REFRESH_TOKEN`.
- Never send email automatically. Drafts only; the owner sends. "Review & send in Gmail" opens a filled-in Gmail
  compose window (their address, subject, body; the owner's Gmail account from SCOUT_FROM_EMAIL) and the owner presses Send.

## Working on the code
- Python 3 with requests, BeautifulSoup/lxml, Jinja2, Pillow, Playwright, anthropic (`requirements.txt`, `.venv/`).
- UI: `ui/index.html`, `ui/app.js`, `ui/app.css` (vanilla JS, Leaflet map). Server: stdlib `ThreadingHTTPServer` plus an SSE stream.
- Templates: `builder/templates/base.html`, `parts.html` (macros), `layouts/*.html`, `report.html`, `overview.html`.
- Test a change on a real saved scan in `reports/` before shipping. The owner restarts the app to pick up changes.
