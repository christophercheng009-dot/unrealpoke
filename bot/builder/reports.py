"""Overview pages for built sites, so you can click through every site and its change report.

  reports/sites.html                         every built site, grouped by scan
  reports/<scan>/sites/index.html            the sites built from one scan
  reports/<scan>/sites/<slug>/report.html    one site: before/after, what changed and why, checklist
All links are relative, so the pages also work when opened straight from the folder."""
from __future__ import annotations

import datetime as dt
import json
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape

from scanner.pipeline import REPORTS

env = Environment(loader=FileSystemLoader(Path(__file__).parent / "templates"),
                  autoescape=select_autoescape(["html"]))

KINDS = {
    "has_site": ("Redesign", "redesign", "They have a site; this one fixes what it's missing"),
    "no_site": ("No website", "new", "No website at all: customers only find their Google listing"),
    "social_only": ("Social page only", "new", "Only a social media page, no real website"),
    "ordering_only": ("Ordering page only", "new", "Only a delivery/ordering platform page, no real website"),
    "directory_site": ("Directory page only", "new", "Only a directory site's page about them (they don't run it)"),
    "down": ("Site down", "new", "Their website was down or broken when scanned"),
    "parked": ("Parked domain", "new", "Their web address shows a parked/for-sale page"),
}
LABELS = {"pass": "Pass", "warn": "Weak", "fail": "Missing", "manual": "At launch"}


def kind(status: str) -> tuple[str, str, str]:
    return KINDS.get(status or "", ("New site", "new", "New website"))


def cls(score) -> str:
    return "g" if score >= 70 else "w" if score >= 50 else "h"


def scan_label(scan_id: str) -> str:
    try:
        m = json.loads((REPORTS / scan_id / "leads.json").read_text()).get("meta", {})
        return m.get("location") or scan_id
    except (OSError, json.JSONDecodeError):
        return scan_id


def _when(iso: str) -> str:
    try:
        return dt.datetime.fromisoformat(iso).strftime("%b %-d, %Y")
    except (ValueError, TypeError):
        return iso or ""


def write_site_report(b: dict) -> Path:
    site_dir = REPORTS / b["scan_id"] / "sites" / b["slug"]
    old_shots = {k: f"../../screenshots/{v}" for k, v in (b["old"].get("screenshots") or {}).items()
                 if (REPORTS / b["scan_id"] / "screenshots" / v).exists()}
    new_shots = {k: v for k, v in (b["new"].get("screenshots") or {}).items() if (site_dir / v).exists()}
    from builder.build import find_lead  # late import: build.py imports this module
    try:
        lead, _ = find_lead(b["scan_id"], b["key"])
        lead_checks = {c["num"]: c["status"] for c in lead.get("checks", [])}
    except (OSError, json.JSONDecodeError, KeyError):
        lead_checks = {}
    rows = []
    for c in b["new"].get("checks", []):
        old = lead_checks.get(c["num"]) if b["old"].get("status") in ("has_site", "directory_site") else None
        note = (c.get("detail") or "") if c["status"] in ("pass", "manual") else (c.get("missing") or c.get("detail") or "")
        rows.append({"num": c["num"], "title": c["title"], "old": old, "new": c["status"], "note": note})
    k = kind(b["old"].get("status"))
    html = env.get_template("report.html").render(
        b=b, kind=k[0], kind_long=k[2], built=_when(b.get("built")), scan_label=scan_label(b["scan_id"]),
        old_shots=old_shots, new_shots=new_shots, checks=rows, cls=cls, label=lambda s: LABELS.get(s, s))
    out = site_dir / "report.html"
    out.write_text(html, encoding="utf-8")
    return out


def _row(b: dict, prefix: str) -> dict:
    k = kind(b["old"].get("status"))
    has = b["old"].get("status") in ("has_site", "directory_site")
    shots = b["new"].get("screenshots") or {}
    base = f"{prefix}{b['slug']}/"
    f = b.get("facts") or {}
    sub = " · ".join(x for x in [f.get("cuisine"), f"{f['rating']}★ ({f.get('reviews_count', 0):,})" if f.get("rating") else "",
                                 f.get("address", "").split(",")[0]] if x)
    return {"name": b["name"], "sub": sub, "kind": k[0], "kind_cls": k[1],
            "old": b["old"].get("score", 0) if has else "None", "old_cls": cls(b["old"].get("score", 0)) if has else "h",
            "new": b["new"]["score"],
            "changes": f"{len(b['changes'])} {'fixes' if has else 'must-haves added'}",
            "site": base + "index.html", "report": base + "report.html",
            "thumb": base + shots["desktop"] if shots.get("desktop") else "", "built": b.get("built", "")}


def _page(groups: list[dict], title: str, subtitle: str, crumb: str, show_group: bool) -> str:
    rows = [r for g in groups for r in g["rows"]]
    return env.get_template("overview.html").render(
        groups=groups, title=title, subtitle=subtitle, crumb=crumb, show_group=show_group, total=len(rows),
        redesigns=sum(1 for r in rows if r["kind_cls"] == "redesign"),
        avg=round(sum(r["new"] for r in rows) / len(rows)) if rows else "–")


def _builds(scan_id: str) -> list[dict]:
    out = []
    for f in (REPORTS / scan_id / "sites").glob("*/build.json"):
        try:
            out.append(json.loads(f.read_text()))
        except json.JSONDecodeError:
            continue
    return sorted(out, key=lambda b: b.get("built", ""), reverse=True)


def write_scan_overview(scan_id: str) -> Path:
    label = scan_label(scan_id)
    rows = [_row(b, "") for b in _builds(scan_id)]
    html = _page([{"label": label, "href": "index.html", "rows": rows}], f"Sites built · {label}",
                 "Click Site to see the new website, Report for what changed and why.",
                 '<a href="../../sites.html">All built sites</a> › ' + label, False)
    out = REPORTS / scan_id / "sites" / "index.html"
    out.write_text(html, encoding="utf-8")
    return out


def write_all_overview() -> Path:
    groups = []
    for d in REPORTS.iterdir() if REPORTS.exists() else []:
        if (d / "sites").is_dir():
            bs = _builds(d.name)
            if bs:
                groups.append({"label": scan_label(d.name), "href": f"{d.name}/sites/index.html",
                               "rows": [_row(b, f"{d.name}/sites/") for b in bs], "latest": bs[0].get("built", "")})
    groups.sort(key=lambda g: g["latest"], reverse=True)
    html = _page(groups, "Built websites", "Every site the builder has made. Click Site to open it, Report for the changes and why.",
                 "", True)
    out = REPORTS / "sites.html"
    out.write_text(html, encoding="utf-8")
    return out


def refresh(build: dict) -> None:
    """Rewrite the report for one build plus both overview pages."""
    write_site_report(build)
    write_scan_overview(build["scan_id"])
    write_all_overview()
