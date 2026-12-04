# Restaurant site scanner

Finds restaurants within a radius, looks at their Google profile, Yelp page and their own
website, grades the site on the 23-point checklist, and ranks them by how much they'd
benefit from a new site. Output is a clickable report showing **what each site doesn't have**.

## Easiest way (Mac)

Double-click **`Scan Restaurants.command`**. The first run installs what it needs and asks for your
Google key; after that it just asks for an area and radius, then opens the report.
(If macOS blocks it the first time: right-click → Open → Open.) Needs Python 3 (python.org).

## Setup by hand (any computer)

```bash
cd bot
pip install -r requirements.txt
python -m playwright install chromium   # real phone/desktop testing + screenshots
cp .env.example .env                    # then paste in your API key
```

API keys (optional but recommended):

| Key | What it adds | Where to get it |
|---|---|---|
| `GOOGLE_PLACES_API_KEY` | Best restaurant list, website on file, hours, rating, review count | Google Cloud console → enable **Places API (New)** → Credentials |
| `YELP_API_KEY` | Yelp rating, reviews, claimed/unclaimed page (paid; skip it if you like) | Yelp Fusion (docs.developer.yelp.com) |

With no keys it still works using OpenStreetMap, which is free but has fewer places and
often no website listed.

## Run it

```bash
python scan.py --location "Arcadia, CA" --radius 2
python scan.py --location "34.1397,-118.0353" --radius 0.5 --limit 25
python scan.py --url https://christophercheng009-dot.github.io/unrealpoke/ --name "Unreal Poke"
python scan.py --csv my_list.csv          # columns: name, website, phone, address
```

### Restaurants with no website

These are usually the best leads, so they get their own section at the top of the report and their
own `no_website.csv`. It covers:

- **No website**: nothing on Google, Yelp or OpenStreetMap
- **Social page only**: their "website" is Facebook, Instagram, Linktree, Yelp, etc.
- **Ordering page only**: their "website" is DoorDash, Toast, ChowNow, Square, etc.
- **Website down / domain expired**: the link on Google is dead or parked

Instead of 23 ❌s, each one gets "why they need a site" talking points built from what they *do* have
(e.g. "4.6★ from 812 reviews but nowhere of their own to send those customers").
"Confirmed" means Google itself has no real website on file; places found only through
OpenStreetMap are marked "Google the name before reaching out", because OSM often lacks websites.

To list only these: `python scan.py --location "Arcadia, CA" --radius 2 --only no-site`

Chains and franchises are skipped automatically (`--include-chains` keeps them). Sites that block
automated visits are listed under "Couldn't check" for you to look at by hand.

Useful flags: `--no-render` (faster, no browser; less accurate on checks 2, 3, 13),
`--max-google-calls 40` (cost cap), `--osm always` (add OpenStreetMap results on top of Google).

Results land in `bot/reports/<location>-<date>/`:

- `report.html`: open in a browser. Sorted best lead first; click a row for the full checklist,
  the "what the site doesn't have" list and phone/desktop screenshots.
- `leads.csv`: same data for a spreadsheet.
- `leads.json`: everything, for the next steps (site builder, outreach email).

## How it scores

- **Site score (0–100)**: the 23 checks, weighted (must-haves ×3, makes-it-good ×2,
  behind-the-scenes ×1.5, nice-to-haves ×0.5). ✅ = full, ⚠️ = half, ❌ = zero, 👀 = needs a human.
- **Opportunity (0–100)**: how much the site needs work, plus a boost for busy, well-rated places
  (lots of reviews = traffic and budget) and for messy Google/Yelp listings. No website at all
  scores highest.

What's automated vs. what needs your eye: photo quality, branding match with the storefront,
whether hours/menu are actually correct, and who updates the site (checks 5, 9, 11, 17) are only
partly checkable by a bot; the report says so.

Note: the bot only loads each restaurant's homepage like a normal visitor would, once per scan.
