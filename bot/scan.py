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
import sys

from scanner.pipeline import run_scan


def main() -> None:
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
    ap.add_argument("--workers", type=int, default=0, help="Sites checked at once (max 4 with browser rendering)")
    ap.add_argument("--only", choices=["all", "no-site", "has-site"], default="all",
                    help="Keep only restaurants without a real website, or only those with one")
    ap.add_argument("--include-chains", action="store_true",
                    help="Also audit chains/franchises (skipped by default: they won't hire you)")
    ap.add_argument("--out", help="Output folder (default reports/<location>-<date>)")
    args = ap.parse_args()
    if not (args.location or args.url or args.csv):
        ap.error("Nothing to scan: give --location, --url or --csv")

    def emit(kind, data):
        if kind == "log":
            print(data["msg"], file=sys.stderr, flush=True)
        elif kind == "result":
            a = data["audit"]
            tag = "" if a["site_status"] == "has_site" else f" [{a['site_status']}]"
            print(f"  [{data['done']}/{data['total']}] {a['restaurant']['name']}{tag}: "
                  f"site {a['site_score']}, opportunity {a['opportunity']}", file=sys.stderr, flush=True)

    out, audits, _ = run_scan({
        "location": args.location, "radius_mi": args.radius,
        "urls": [(args.name[i] if i < len(args.name) else "", u) for i, u in enumerate(args.url)],
        "csv_path": args.csv, "limit": args.limit, "osm": args.osm, "max_google_calls": args.max_google_calls,
        "render": not args.no_render, "no_yelp_details": args.no_yelp_details, "workers": args.workers,
        "only": args.only, "include_chains": args.include_chains, "out": args.out,
    }, emit)
    nosite = [a for a in audits if a.no_site]
    print(f"\nDone. Open {out / 'report.html'}")
    print(f"{len(nosite)} of {len(audits)} have no real website → {out / 'no_website.csv'}")
    print("Top leads:")
    for a in audits[:10]:
        miss = "; ".join(list(dict.fromkeys(a.missing))[:2])
        print(f"  {a.opportunity:>3}  {a.restaurant.name[:34]:<34} site {a.site_score:>3}  {miss[:90]}")


if __name__ == "__main__":
    sys.exit(main())
