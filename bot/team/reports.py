"""Daily reports: every bot files one each day, and the Manager sums them up for the boss.

Each report says what the bot did (from the activity feed), its numbers, the quality issues on its desk,
and what it plans next (from today's plan). Written from real data, free, no AI. The first time the city
is opened each day, yesterday's and today's reports are filed; you can also refile today's at any time.
Saved in reports/team/daily/<date>.json."""
from __future__ import annotations

import datetime as dt
import json
from pathlib import Path

from . import activity, meeting, metrics, quality
from .agents import AGENTS, BY_ID

ROOT = Path(__file__).resolve().parent.parent
DAILY = ROOT / "reports" / "team" / "daily"


def _events_on(day: dt.date) -> list[dict]:
    return [e for e in activity.recent(2000) if e.get("at", "").startswith(day.isoformat())]


def file_report(day: dt.date | None = None) -> dict:
    from planner.plan import plan
    day = day or dt.date.today()
    ev = _events_on(day)
    m, q, p = metrics.gather(), quality.run(), plan()
    tasks = p["tasks"]
    by = lambda a: [e["text"] for e in reversed(ev) if e.get("agent") == a]
    flags = lambda a: [f for f in q["flags"] if f["agent"] == a]
    L, B, E, O = m["leads"], m["builds"], m["emails"], m["outcomes"]
    pipe = {s["stage"]: s["count"] for s in p["pipeline"]}
    nexts = {
        "scout": (["Scan a new area: strong leads are running low"] if L.get("strong", 0) < 10
                  else [f"{L.get('strong', 0)} strong leads ready for the Builder"]),
        "builder": [t["title"] for t in tasks if t["kind"] == "build"][:4],
        "writer": [t["title"] for t in tasks if t["kind"] in ("draft", "follow_up")][:4],
        "planner": [t["title"] for t in tasks if t["kind"] in ("prep", "reply", "outcome", "send")][:4],
    }
    numbers = {
        "scout": [f"{L.get('total', 0)} restaurants checked", f"{L.get('no_site', 0)} with no real site", f"{L.get('strong', 0)} strong leads",
                  f"{m['franchises_skipped']} chains skipped"],
        "builder": [f"{B['count']} sites built", f"average {B['avg_after'] or '–'}/100" + (f" (old sites {B['avg_before']})" if B["avg_before"] else "")],
        "writer": [f"{E['count']} emails written", f"{E['you_edited']} edited by you", f"{E['no_address_found']} without an address"],
        "planner": [f"{pipe.get('sent', 0)} emailed", f"{pipe.get('replied', 0)} replied", f"{pipe.get('meeting', 0)} meetings",
                    f"{pipe.get('won', 0)} won"],
    }
    reports = []
    for a in AGENTS:
        if a["id"] == "manager":
            continue
        did = by(a["id"])
        fl = flags(a["id"])
        headline = (f"Busy day: {len(did)} thing{'s' if len(did) != 1 else ''} done." if did else "Quiet day: nothing new today.")
        if fl:
            hi = sum(1 for f in fl if f["severity"] == "high")
            headline += f" {len(fl)} quality issue{'s' if len(fl) != 1 else ''} to fix" + (f", {hi} serious." if hi else ".")
        reports.append({"agent": a["id"], "grade": q["grades"].get(a["id"], "–"), "headline": headline, "did": did[:10],
                        "numbers": numbers[a["id"]], "issues": [f"{f['title']}: {f['detail']}" for f in fl[:5]],
                        "next": nexts[a["id"]] or ["Nothing waiting"]})
    total_did = sum(len(r["did"]) for r in reports)
    hi = q["summary"]["high"]
    urgent = [t["title"] for t in tasks if t["kind"] in ("prep", "reply")][:3]
    summary = (f"Boss, here's {('today' if day == dt.date.today() else day.strftime('%A'))}: {total_did} things got done across the team. "
               f"Pipeline: {pipe.get('found', 0)} strong leads waiting, {pipe.get('built', 0) + pipe.get('drafted', 0)} sites ready to pitch, "
               f"{pipe.get('sent', 0)} emails out, {pipe.get('meeting', 0)} meetings, {pipe.get('won', 0)} won. "
               + (f"{hi} serious quality issue{'s' if hi != 1 else ''} need fixing before anything goes out. " if hi else "Quality looks good. ")
               + (f"Most urgent: {'; '.join(urgent)}." if urgent else ""))
    rec = {"date": day.isoformat(), "filed": dt.datetime.now().isoformat(timespec="seconds"),
           "manager": {"agent": "manager", "summary": summary, "grades": q["grades"], "quality": q["summary"],
                       "decide": [i["title"] for i in meeting.ideas() if i["status"] == "proposed"][:5]},
           "reports": reports}
    DAILY.mkdir(parents=True, exist_ok=True)
    (DAILY / f"{day.isoformat()}.json").write_text(json.dumps(rec, indent=1, ensure_ascii=False), encoding="utf-8")
    return rec


def get(day: dt.date | None = None, refresh: bool = False) -> dict:
    day = day or dt.date.today()
    f = DAILY / f"{day.isoformat()}.json"
    if f.exists() and not refresh:
        try:
            rec = json.loads(f.read_text())
            # today's report goes stale as the day goes on: refile it if it's over an hour old
            if day != dt.date.today() or dt.datetime.now() - dt.datetime.fromisoformat(rec["filed"]) < dt.timedelta(hours=1):
                return rec
        except (json.JSONDecodeError, KeyError, ValueError):
            pass
    first_today = not f.exists()
    rec = file_report(day)
    if first_today and day == dt.date.today():
        activity.log("manager", "Daily reports are in. Open The Scout City Daily for the briefing.", "report")
    return rec


def days(n: int = 14) -> list[str]:
    return sorted((f.stem for f in DAILY.glob("*.json")), reverse=True)[:n] if DAILY.exists() else []
