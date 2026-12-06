"""Write the results: report.html (for you to read), leads.csv (spreadsheet), leads.json (for later steps)."""
from __future__ import annotations

import csv
import datetime as dt
import html
import json
from pathlib import Path

from .models import Audit, PASS, WARN, FAIL, MANUAL

ICON = {PASS: "✅", WARN: "⚠️", FAIL: "❌", MANUAL: "👀"}
E = html.escape


STATUS_LABEL = {"has_site": "Has website", "no_site": "No website", "social_only": "Social page only",
                "ordering_only": "Ordering page only", "directory_site": "Directory page only", "down": "Website down", "parked": "Domain expired/parked",
                "blocked": "Couldn't check"}


def write_csv(audits: list[Audit], path: Path) -> None:
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["opportunity", "site_status", "no_site_confidence", "site_score", "name", "address", "distance_m", "phone", "website", "platform",
                    "google_rating", "google_reviews", "yelp_rating", "yelp_reviews", "google_maps", "yelp_url",
                    "failed_checks", "what_site_is_missing"])
        for a in audits:
            r = a.restaurant
            w.writerow([a.opportunity, STATUS_LABEL.get(a.site_status, a.site_status), a.no_site_confidence,
                        a.site_score, r.name, r.address, r.distance_m, r.phone, a.final_url or r.website,
                        a.platform or ("(none)" if a.error else ""), r.google.get("rating"), r.google.get("reviews"),
                        r.yelp.get("rating"), r.yelp.get("reviews"), r.google.get("maps_url", ""), r.yelp.get("url", ""),
                        " ".join(str(c.num) for c in a.checks if c.status == FAIL),
                        " | ".join(dict.fromkeys(a.missing))])


def write_json(audits: list[Audit], path: Path, meta: dict) -> None:
    path.write_text(json.dumps({"meta": meta, "results": [a.to_dict() for a in audits]}, indent=2), encoding="utf-8")


def _badge(score: int, invert=False) -> str:
    good = score >= 75 if not invert else score < 40
    bad = score < 50 if not invert else score >= 65
    cls = "good" if good else "bad" if bad else "mid"
    return f'<span class="badge {cls}">{score}</span>'


def _card(a: Audit, i: int) -> str:
    r = a.restaurant
    site = a.final_url or r.website
    rows = []
    group = None
    shown = a.checks + a.listing_checks
    if a.site_status == "blocked":
        rows.append('<tr class="manual"><td>👀</td><td><b>Checks 1–23</b></td>'
                    '<td>Not checked: the site blocks automated visits.</td></tr>')
        shown = a.listing_checks
    elif not a.has_site:  # 23 identical ❌ rows add nothing; collapse them
        rows.append('<tr class="fail"><td>❌</td><td><b>Checks 1–23</b></td>'
                    '<td>Nothing to check: there is no working website of their own.</td></tr>')
        shown = a.listing_checks
    for c in shown:
        if c.group != group:
            group = c.group
            rows.append(f'<tr class="grp"><td colspan="3">{E(group)}</td></tr>')
        rows.append(f'<tr class="{c.status}"><td>{ICON[c.status]}</td><td><b>{c.num if c.num < 100 else ""}'
                    f'{". " if c.num < 100 else ""}{E(c.title)}</b></td><td>{E(c.detail)}</td></tr>')
    missing = list(dict.fromkeys(a.missing))
    miss_html = "".join(f"<li>{E(m)}</li>" for m in missing) or "<li>Nothing major. This site is in good shape.</li>"
    shots = "".join(f'<figure><img loading="lazy" src="screenshots/{E(v)}" alt="{E(k)} view"><figcaption>{E(k)}</figcaption></figure>'
                    for k, v in a.screenshots.items())
    links = []
    if site:
        links.append(f'<a href="{E(site)}" target="_blank" rel="noopener">Website</a>')
    if r.google.get("maps_url"):
        links.append(f'<a href="{E(r.google["maps_url"])}" target="_blank" rel="noopener">Google</a>')
    if r.yelp.get("url"):
        links.append(f'<a href="{E(r.yelp["url"])}" target="_blank" rel="noopener">Yelp</a>')
    meta = " · ".join(x for x in [E(r.address), E(r.phone), E(r.cuisine),
                                  f"{r.distance_m} m away" if r.distance_m is not None else ""] if x)
    note = f'<p class="err">⚠️ {E(STATUS_LABEL.get(a.site_status, ""))}: {E(a.error)}</p>' if a.error else ""
    if a.no_site_confidence == "check":
        note += ('<p class="muted">Only OpenStreetMap was checked, which often lacks websites. '
                 'Google the name before reaching out.</p>')
    elif a.no_site_confidence == "verify":
        note += ('<p class="muted">The scanner couldn\'t connect. Open the site yourself before pitching: '
                 'it may be a temporary or network problem.</p>')
    elif a.no_site_confidence == "high":
        note += '<p class="muted">Confirmed: their Google profile has no real website on file.</p>' 
    if a.platform:
        note += f'<p class="muted">Built with: {E(a.platform)}{"" if a.rendered else " · not rendered in a browser"}</p>'
    return f"""
<details class="card" id="r{i}">
  <summary>
    <span class="opp">{_badge(a.opportunity, invert=True)}</span>
    <span class="name">{E(r.name)}{"" if a.has_site else f' <i class="pill">{E(STATUS_LABEL[a.site_status])}</i>'}<small>{E(site or "no website")}</small></span>
    <span class="score">{_badge(a.site_score)}</span>
    <span class="rating">{E(str(r.google.get("rating") or r.yelp.get("rating") or "–"))}★
      <small>{E(str(max(r.google.get("reviews") or 0, r.yelp.get("reviews") or 0)))} reviews</small></span>
    <span class="top">{E("; ".join(missing[:3]) or "—")}</span>
  </summary>
  <div class="body">
    <p class="muted">{meta}</p>
    <p class="links">{" · ".join(links)}</p>
    {note}
    <div class="cols">
      <div><h3>{"Why they need a site" if a.no_site else "What the site doesn't have" if a.has_site else "Note"}</h3><ul class="missing">{miss_html}</ul>{f'<div class="shots">{shots}</div>' if shots else ''}</div>
      <div><h3>Full checklist</h3><table>{''.join(rows)}</table></div>
    </div>
  </div>
</details>"""


def write_html(audits: list[Audit], path: Path, meta: dict) -> None:
    n = len(audits)
    nosite = [a for a in audits if a.no_site]
    withsite = [a for a in audits if a.has_site]
    blocked = [a for a in audits if a.site_status == "blocked"]
    no_site = len(nosite)
    hot = sum(1 for a in audits if a.opportunity >= 60)
    head = ('<div class="head"><span>Opportunity</span><span>Restaurant</span><span>Site score</span>'
            '<span>Rating</span><span>{}</span></div>')
    cards = ""
    if nosite:
        cards += (f'<h2 class="sec" data-sec>No real website ({len(nosite)})</h2>'
                  '<p class="muted" data-sec>No site, only a Facebook/Instagram/ordering page, or a dead domain. '
                  'Sorted by how established they are.</p>' + head.format("Why they need one")
                  + "".join(_card(a, i) for i, a in enumerate(nosite)))
    if withsite:
        cards += (f'<h2 class="sec" data-sec>Has a website ({len(withsite)})</h2>' + head.format("Biggest gaps")
                  + "".join(_card(a, i + len(nosite)) for i, a in enumerate(withsite)))
    if blocked:
        cards += (f'<h2 class="sec" data-sec>Couldn\'t check ({len(blocked)})</h2>'
                  '<p class="muted" data-sec>These sites block automated visits. Open them on your phone and judge by eye.</p>'
                  + head.format("Note") + "".join(_card(a, i + len(nosite) + len(withsite)) for i, a in enumerate(blocked)))
    when = dt.datetime.now().strftime("%b %d, %Y %H:%M")
    doc = f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Restaurant site scan: {E(meta.get("location", ""))}</title>
<style>
:root{{--ink:#17140f;--paper:#faf7f2;--line:#e6dfd3;--muted:#6f675c;--good:#1f7a3d;--mid:#a86a00;--bad:#c0262b}}
*{{box-sizing:border-box}}body{{margin:0;font:15px/1.5 system-ui,-apple-system,Segoe UI,Roboto,sans-serif;background:var(--paper);color:var(--ink)}}
.wrap{{max-width:1200px;margin:0 auto;padding:28px 20px 80px}}
h1{{margin:0 0 4px;font-size:1.7rem}}h3{{margin:0 0 8px;font-size:1rem}}.muted{{color:var(--muted)}}
.stats{{display:flex;gap:14px;flex-wrap:wrap;margin:18px 0}}.stat{{background:#fff;border:1px solid var(--line);border-radius:10px;padding:12px 16px;min-width:150px}}
.stat b{{display:block;font-size:1.6rem}}
.tools{{display:flex;gap:10px;flex-wrap:wrap;margin:14px 0}}input,select{{font:inherit;padding:8px 10px;border:1px solid var(--line);border-radius:8px;background:#fff}}
input{{flex:1;min-width:220px}}
.head,summary{{display:grid;grid-template-columns:96px minmax(180px,1.3fr) 70px 110px 2fr;gap:12px;align-items:center}}
.head{{font-size:.75rem;text-transform:uppercase;letter-spacing:.08em;color:var(--muted);padding:0 14px 6px}}
.card{{background:#fff;border:1px solid var(--line);border-radius:10px;margin:8px 0}}
summary{{list-style:none;cursor:pointer;padding:12px 14px}}summary::-webkit-details-marker{{display:none}}
.name{{font-weight:650}}.name small,.rating small{{display:block;font-weight:400;color:var(--muted);font-size:.8rem;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}}
.top{{font-size:.85rem;color:var(--muted)}}
.badge{{display:inline-block;min-width:42px;text-align:center;padding:3px 8px;border-radius:999px;font-weight:700;color:#fff}}
.good{{background:var(--good)}}.mid{{background:var(--mid)}}.bad{{background:var(--bad)}}
.body{{padding:4px 18px 18px;border-top:1px solid var(--line)}}.links a{{color:#0b57d0}}
.err{{color:var(--bad);font-weight:600}}
.sec{{margin:34px 0 4px;font-size:1.25rem}}.pill{{font-style:normal;font-size:.7rem;font-weight:700;background:#fde8e8;color:var(--bad);padding:2px 8px;border-radius:999px;margin-left:6px;vertical-align:2px}}
.cols{{display:grid;grid-template-columns:1fr 1.6fr;gap:24px}}
.missing li{{margin:4px 0}}
table{{border-collapse:collapse;width:100%;font-size:.86rem}}td{{border-top:1px solid var(--line);padding:6px;vertical-align:top}}
tr.grp td{{font-weight:700;text-transform:uppercase;font-size:.72rem;letter-spacing:.08em;color:var(--muted);padding-top:12px}}
tr.fail td:nth-child(2){{color:var(--bad)}}tr.warn td:nth-child(2){{color:var(--mid)}}
.shots{{display:flex;gap:10px;margin-top:14px;align-items:flex-start}}.shots figure{{margin:0}}
.shots img{{border:1px solid var(--line);border-radius:8px;max-height:420px;width:auto;max-width:100%}}
.shots figcaption{{font-size:.75rem;color:var(--muted)}}
@media(max-width:800px){{.head{{display:none}}summary{{grid-template-columns:60px 1fr 60px}}.rating,.top{{display:none}}.cols{{grid-template-columns:1fr}}}}
</style></head><body><div class="wrap">
<h1>Restaurant website scan</h1>
<p class="muted">{E(meta.get("location", ""))} · {E(str(meta.get("radius_m", "")))} m radius · sources: {E(", ".join(meta.get("sources", [])))} · {when}</p>
<div class="stats">
  <div class="stat"><b>{n}</b>restaurants scanned</div>
  <div class="stat"><b>{no_site}</b>with no real website</div>
  <div class="stat"><b>{hot}</b>strong leads (opportunity ≥ 60)</div>
</div>
<p class="muted"><b>Opportunity</b> (left, red = best lead) = how much the site needs work, boosted for busy, well-rated places.
<b>Site score</b> = how well the site does on the 23-point checklist. Click a row for the details.</p>
<div class="tools"><input id="q" placeholder="Filter by name, address, platform or missing item…">
<select id="f"><option value="">All</option><option value="nosite">No website</option><option value="hot">Opportunity ≥ 60</option></select></div>
{cards}
</div>
<script>
const q=document.getElementById('q'),f=document.getElementById('f');
function run(){{const t=q.value.toLowerCase();document.querySelectorAll('.card').forEach(c=>{{
 const s=c.textContent.toLowerCase(),opp=+c.querySelector('.opp').textContent,nos=!!c.querySelector('.pill');
 let ok=!t||s.includes(t);if(f.value==='nosite')ok=ok&&nos;if(f.value==='hot')ok=ok&&opp>=60;c.style.display=ok?'':'none';}});}}
q.oninput=run;f.onchange=run;
</script></body></html>"""
    path.write_text(doc, encoding="utf-8")
