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
   kept beside your edits). You review and send it yourself.
4. **Planner** (`planner/`): the Plan tab. Today's to-dos across all scans (meetings to prep, replies, follow-ups due
   after 5 days, emails to send or draft, best leads to build), the pipeline counts, and meetings with a calendar
   invite (.ics) carrying the Zoom link and prep notes. Restaurants book through the booking link in the email;
   times agreed by reply are logged here.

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
- Keep text readable: contrast-checked colors (`builder/palette.py`).

### Never
- Don't scrape Instagram, Yelp, Tock or Facebook, and don't get around bot walls or captchas. Mark them "check by hand".
- Don't use the Yelp API (too expensive). Don't use Google Custom Search (closed to new customers).
- Never commit keys. Keys live only in `.env` (gitignored): `GOOGLE_PLACES_API_KEY`, `BRAVE_SEARCH_API_KEY`,
  `ANTHROPIC_API_KEY`.
- Never send email automatically. Drafts only; the owner sends.

## Working on the code
- Python 3 with requests, BeautifulSoup/lxml, Jinja2, Pillow, Playwright, anthropic (`requirements.txt`, `.venv/`).
- UI: `ui/index.html`, `ui/app.js`, `ui/app.css` (vanilla JS, Leaflet map). Server: stdlib `ThreadingHTTPServer` plus an SSE stream.
- Templates: `builder/templates/base.html`, `parts.html` (macros), `layouts/*.html`, `report.html`, `overview.html`.
- Test a change on a real saved scan in `reports/` before shipping. The owner restarts the app to pick up changes.
