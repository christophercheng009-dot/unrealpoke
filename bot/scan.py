#!/usr/bin/env python3
"""Scan local restaurants and grade their websites against the 23-point checklist.

Examples
  # Everything within 2 miles of a city (Google + Yelp if keys are set, else OpenStreetMap)
  python scan.py --location "Arcadia, CA" --radius 2

  # Around coordinates, first 30 places only, skip the browser rendering
  python scan.py --location "34.1397,-118.0353" --radius 1 --limit 30 --no-render

  # Just audit specific sites
  python scan.py --url https://christophercheng009-dot.github.io/unrealpoke/ --url example.com

  # Audit a list you already have (CSV with columns: name, website[, phone, address])
  python scan.py --csv my_leads.csv
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import os
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlparse

from scanner.audit import audit
from scanner.discover import discover, geocode, log
from scanner.models import Restaurant
from scanner.render import Renderer
from scanner.report import write_csv, write_html, write_json


def slugify(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")[:50] or "site"


def load_env(path: Path) -> None:
    """Tiny .env loader so API keys can live in bot/.env."""
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        if "=" in line and not line.strip().startswith("#"):
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def main() -> None:
    here = Path(__file__).resolve().parent
    load_env(here / ".env")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--location", help='City/address or "lat,lng" to search around')
    ap.add_argument("--radius", type=float, default=1.0, help="Search radius in miles (default 1)")
    ap.add_argument("--url", action="append", default=[], help="Audit this site (repeatable)")
    ap.add_argument("--name", action="append", default=[], help="Name for each --url, in order")
    ap.add_argument("--csv", help="CSV of restaurants to audit (name, website, phone, address)")
    ap.add_argument("--limit", type=int, default=0, help="Only audit the first N places found")
    ap.add_argument("--osm", choices=["auto", "always", "never"], default="auto",
                    help="Use OpenStreetMap: auto = only when no Google key (default)")
    ap.add_argument("--max-google-calls", type=int, default=40, help="Cap on Google Places requests (cost control)")
    ap.add_argument("--no-render", action="store_true", help="Skip real-browser phone/desktop checks (faster)")
    ap.add_argument("--no-yelp-details", action="store_true", help="Skip per-business Yelp lookups (fewer API calls)")
    ap.add_argument("--workers", type=int, default=8, help="Parallel site fetches when not rendering")
    ap.add_argument("--only", choices=["all", "no-site", "has-site"], default="all",
                    help="Keep only restaurants without a real website, or only those with one")
    ap.add_argument("--out", help="Output folder (default reports/<location>-<date>)")
    args = ap.parse_args()

    rests: list[Restaurant] = []
    meta: dict = {"sources": []}
    if args.location:
        lat, lng = geocode(args.location)
        radius_m = args.radius * 1609.34
        log(f"Searching {args.radius} mi around {args.location} ({lat:.5f}, {lng:.5f})")
        if not os.environ.get("GOOGLE_PLACES_API_KEY"):
            log("  (no GOOGLE_PLACES_API_KEY set: Google listing checks are skipped)")
        if not os.environ.get("YELP_API_KEY"):
            log("  (no YELP_API_KEY set: Yelp listing checks are skipped)")
        rests += discover(lat, lng, radius_m, args.osm, args.max_google_calls, not args.no_yelp_details)
        meta.update(location=args.location, lat=lat, lng=lng, radius_m=round(radius_m))
    for i, u in enumerate(args.url):
        name = args.name[i] if i < len(args.name) else urlparse(u if "//" in u else "//" + u).netloc
        rests.append(Restaurant(name=name, website=u, sources=["manual"]))
    if args.csv:
        with open(args.csv, newline="", encoding="utf-8-sig") as f:
            for row in csv.DictReader(f):
                row = {k.strip().lower(): (v or "").strip() for k, v in row.items() if k}
                rests.append(Restaurant(name=row.get("name", "?"), website=row.get("website", ""),
                                        phone=row.get("phone", ""), address=row.get("address", ""), sources=["csv"]))
    if not rests:
        ap.error("Nothing to scan: give --location, --url or --csv")
    if args.limit:
        rests = rests[: args.limit]
    meta["sources"] = sorted({s for r in rests for s in r.sources})
    meta.setdefault("location", args.location or "manual list")
    meta.setdefault("radius_m", "")

    label = slugify(args.location or (rests[0].name if len(rests) == 1 else "manual"))
    out = Path(args.out) if args.out else here / "reports" / f"{label}-{dt.date.today():%Y%m%d}"
    out.mkdir(parents=True, exist_ok=True)
    log(f"Auditing {len(rests)} restaurants → {out}")

    audits = []
    if args.no_render:
        def job(ix_r):
            ix, r = ix_r
            a = audit(r, None, f"{ix:03d}-{slugify(r.name)}")
            log(f"  [{ix + 1}/{len(rests)}] {r.name}: site {a.site_score}, opportunity {a.opportunity}")
            return a
        with ThreadPoolExecutor(args.workers) as ex:
            audits = list(ex.map(job, enumerate(rests)))
    else:
        with Renderer(out / "screenshots") as rd:
            if not rd.available:
                log(f"  Browser checks off: {rd.reason}")
            for ix, r in enumerate(rests):
                a = audit(r, rd, f"{ix:03d}-{slugify(r.name)}")
                log(f"  [{ix + 1}/{len(rests)}] {r.name}: site {a.site_score}, opportunity {a.opportunity}")
                audits.append(a)

    if args.only == "no-site":
        audits = [a for a in audits if not a.has_site]
    elif args.only == "has-site":
        audits = [a for a in audits if a.has_site]
    audits.sort(key=lambda a: (-a.opportunity, a.site_score))
    write_html(audits, out / "report.html", meta)
    write_csv(audits, out / "leads.csv")
    nosite = [a for a in audits if not a.has_site]
    write_csv(nosite, out / "no_website.csv")
    write_json(audits, out / "leads.json", meta)
    print(f"\nDone. Open {out / 'report.html'}")
    print(f"{len(nosite)} of {len(audits)} have no real website → {out / 'no_website.csv'}")
    print(f"Top leads:")
    for a in audits[:10]:
        miss = "; ".join(list(dict.fromkeys(a.missing))[:2])
        print(f"  {a.opportunity:>3}  {a.restaurant.name[:34]:<34} site {a.site_score:>3}  {miss[:90]}")


if __name__ == "__main__":
    sys.exit(main())
