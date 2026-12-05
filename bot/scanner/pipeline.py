"""The scan engine shared by the desktop app (app.py) and the command line (scan.py).

run_scan() reports progress through an `emit(kind, data)` callback:
  log      {"msg"}                                   a line of progress text
  phase    {"phase", "label"}                        locating / searching / checking / saving
  found    {"total", "chains", "center", "radius_m"}  restaurants to check
  result   {"done", "total", "audit"}                one restaurant graded (full audit dict)
  done     {"scan_id", "out", "count", "no_site"}
"""
from __future__ import annotations

import csv
import datetime as dt
import json
import os
import re
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable
from urllib.parse import urlparse

from . import discover as disc
from .audit import _finish_no_site, audit, classify_url
from .findsite import find_own_site
from .chains import split_chains
from .models import Audit, Restaurant
from .render import Renderer
from .report import write_csv, write_html, write_json

ROOT = Path(__file__).resolve().parent.parent
REPORTS = ROOT / "reports"
Emit = Callable[[str, dict], None]


class Cancelled(Exception):
    pass


def slugify(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")[:50] or "site"


def load_env(path: Path = ROOT / ".env", override: bool = False) -> None:
    """Tiny .env loader so API keys can live in bot/.env."""
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        if "=" in line and not line.strip().startswith("#"):
            k, v = line.split("=", 1)
            k, v = k.strip(), v.strip().strip('"').strip("'")
            if override:
                os.environ[k] = v
            else:
                os.environ.setdefault(k, v)


def save_env(values: dict[str, str], path: Path = ROOT / ".env") -> None:
    current: dict[str, str] = {}
    if path.exists():
        for line in path.read_text().splitlines():
            if "=" in line and not line.strip().startswith("#"):
                k, v = line.split("=", 1)
                current[k.strip()] = v.strip()
    current.update({k: v for k, v in values.items()})
    path.write_text("".join(f"{k}={v}\n" for k, v in current.items() if v))
    for k, v in values.items():
        if v:
            os.environ[k] = v
        else:
            os.environ.pop(k, None)


def write_outputs(audits: list[Audit], out: Path, meta: dict) -> None:
    audits.sort(key=lambda a: (-a.opportunity, a.site_score))
    write_html(audits, out / "report.html", meta)
    write_csv(audits, out / "leads.csv")
    write_csv([a for a in audits if a.no_site], out / "no_website.csv")
    write_json(audits, out / "leads.json", meta)


def _city_of(address: str) -> str:
    parts = [p.strip() for p in (address or "").split(",")]
    return parts[-3] if len(parts) >= 3 else ""


def run_scan(opts: dict, emit: Emit, cancel: threading.Event | None = None) -> tuple[Path, list[Audit], dict]:
    """opts: location, radius_mi, urls [(name, url)], csv_path, include_chains, render,
    max_google_calls, workers, only (all/no-site/has-site), osm, limit, out."""
    cancel = cancel or threading.Event()
    log = lambda m: emit("log", {"msg": m})
    disc.LOG_HOOK = log
    load_env()

    rests: list[Restaurant] = []
    meta: dict = {"sources": [], "started": dt.datetime.now().isoformat(timespec="seconds")}
    location = (opts.get("location") or "").strip()
    radius_mi = float(opts.get("radius_mi") or 1)
    osm = opts.get("osm", "auto")
    if location:
        emit("phase", {"phase": "locating", "label": f"Finding {opts.get('label') or location}"})
        lat, lng = disc.geocode(location)
        radius_m = radius_mi * 1609.34
        meta.update(location=opts.get("label") or location, lat=lat, lng=lng, radius_m=round(radius_m),
                    radius_mi=radius_mi)
        emit("phase", {"phase": "searching", "label": "Searching for restaurants",
                       "center": [lat, lng], "radius_m": radius_m})
        log(f"Searching {radius_mi:g} mi around {opts.get('label') or location}")
        if not os.environ.get("GOOGLE_PLACES_API_KEY"):
            log("No Google key set: using free OpenStreetMap data (fewer places, no ratings)")
        # Cache today's search so re-running doesn't pay Google again.
        cache = REPORTS / ".cache" / f"{lat:.4f}_{lng:.4f}_{int(radius_m)}_{osm}_{dt.date.today():%Y%m%d}.json"
        if cache.exists():
            found = [Restaurant(**d) for d in json.loads(cache.read_text())]
            log(f"Using today's saved search results ({len(found)} places), no Google charge")
        else:
            found = disc.discover(lat, lng, radius_m, osm, int(opts.get("max_google_calls") or 40),
                                  not opts.get("no_yelp_details"))
            cache.parent.mkdir(parents=True, exist_ok=True)
            cache.write_text(json.dumps([r.to_dict() for r in found]))
        rests += found
    for name, url in opts.get("urls") or []:
        rests.append(Restaurant(name=name or urlparse(url if "//" in url else "//" + url).netloc,
                                website=url, sources=["manual"]))
    if opts.get("csv_path"):
        with open(opts["csv_path"], newline="", encoding="utf-8-sig") as f:
            for row in csv.DictReader(f):
                row = {k.strip().lower(): (v or "").strip() for k, v in row.items() if k}
                rests.append(Restaurant(name=row.get("name", "?"), website=row.get("website", ""),
                                        phone=row.get("phone", ""), address=row.get("address", ""), sources=["csv"]))
    if not rests:
        raise ValueError("No restaurants found to check")

    chains: list = []
    skip_chains = not opts.get("include_chains")
    if skip_chains and location:
        rests, chains = split_chains(rests)
        if chains:
            log(f"Skipping {len(chains)} chains/franchises: " + ", ".join(r.name for r, _ in chains[:10])
                + ("…" if len(chains) > 10 else ""))
    if opts.get("limit"):
        rests = rests[: int(opts["limit"])]
    meta["sources"] = sorted({s for r in rests for s in r.sources})
    meta.setdefault("location", location or "manual list")
    meta.setdefault("radius_m", "")
    meta["chains_skipped"] = [r.name for r, _ in chains]

    label = slugify(opts.get("label") or location or (rests[0].name if len(rests) == 1 else "manual"))
    out = Path(opts["out"]) if opts.get("out") else REPORTS / f"{label}-{dt.datetime.now():%Y%m%d-%H%M}"
    out.mkdir(parents=True, exist_ok=True)
    emit("found", {"scan_id": out.name, "total": len(rests), "chains": len(chains), "center": [meta.get("lat"), meta.get("lng")],
                   "radius_m": meta.get("radius_m"),
                   "places": [{"name": r.name, "lat": r.lat, "lng": r.lng} for r in rests]})
    emit("phase", {"phase": "checking", "label": f"Checking {len(rests)} websites"})
    log(f"Checking {len(rests)} restaurants")

    render = opts.get("render", True)
    audits: list[Audit] = []
    done = [0]
    lock = threading.Lock()
    local = threading.local()
    renderers: list[Renderer] = []

    def job(ix_r):
        ix, r = ix_r
        if cancel.is_set():
            return None
        rd = None
        if render:
            rd = getattr(local, "rd", None)
            if rd is None:  # one browser per worker thread
                rd = local.rd = Renderer(out / "screenshots").__enter__()
                with lock:
                    renderers.append(rd)
                    if not rd.available and len(renderers) == 1:
                        log(f"Browser checks off: {rd.reason}")
        listed = r.website
        found = {}
        if opts.get("find_sites", True) and classify_url(r.website)[0] != "has_site" and not cancel.is_set():
            try:
                found = find_own_site(r.name, r.phone, r.address, _city_of(r.address))
            except Exception as e:
                found = {"searched": [f"site search failed: {type(e).__name__}"]}
            if found.get("url"):
                r.website = found["url"]
                r.sources.append("own-site search")
                with lock:
                    log(f"{r.name}: found their own site {found['url']} ({found['how']}, {found['why']})")
        try:
            a = audit(r, rd, f"{ix:03d}-{slugify(r.name)}", skip_franchise=skip_chains)
        except Exception as e:  # never let one weird site kill the whole scan
            a = _finish_no_site(Audit(restaurant=r, site_url=r.website), "down", f"audit failed: {type(e).__name__}")
        if found:
            a.own_site_search = {"listed": listed, **found}
            if found.get("url") and a.has_site:
                a.pitch_notes.append(f"Their website ({found['url']}) isn't linked from their Google listing"
                                     + (f" (Google shows {listed})" if listed else "") + ", so most searchers never find it.")
        with lock:
            done[0] += 1
            if a.franchise and skip_chains:
                chains.append((r, a.franchise))
                log(f"Skipping {r.name}: looks like a franchise ({a.franchise})")
                emit("progress", {"done": done[0], "total": len(rests)})
                return None
            emit("result", {"done": done[0], "total": len(rests), "audit": a.to_dict()})
        return a

    workers = int(opts.get("workers") or (4 if render else 8))
    if render:
        workers = min(workers, 4)
    try:
        with ThreadPoolExecutor(workers) as ex:
            audits = [a for a in ex.map(job, enumerate(rests)) if a is not None]
    finally:
        for rd in renderers:
            try:
                rd.__exit__(None, None, None)
            except Exception:
                pass  # browsers are cleaned up when the process exits anyway

    only = opts.get("only", "all")
    if only == "no-site":
        audits = [a for a in audits if a.no_site]
    elif only == "has-site":
        audits = [a for a in audits if a.has_site]
    emit("phase", {"phase": "saving", "label": "Saving report"})
    meta["include_chains"] = not skip_chains
    meta["chains_skipped"] = [r.name for r, _ in chains]
    meta["chains_detail"] = [{"name": r.name, "why": why} for r, why in chains]
    meta["finished"] = dt.datetime.now().isoformat(timespec="seconds")
    meta["cancelled"] = cancel.is_set()
    write_outputs(audits, out, meta)
    emit("done", {"scan_id": out.name, "out": str(out), "count": len(audits),
                  "no_site": sum(1 for a in audits if a.no_site)})
    if cancel.is_set():
        raise Cancelled(str(out))
    return out, audits, meta
