"""Bot 4: the planner. Looks across every scan, site and email and works out what to do next.

  - Today's to-dos, most valuable first: meetings to prep for, replies to answer, follow-ups that are due,
    drafted emails to send, built sites still needing an email, and the best leads that don't have a site yet.
  - The pipeline: how many leads are at each step (found, built, emailed, replied, meeting, won).
  - Meetings: when you book one, it's saved with the email record and you get a calendar invite (.ics) with
    your Google Meet link and prep notes (their scores, the main changes, the price range from playbook.md).

The restaurant books a time itself through the booking link in the email (a Google Calendar booking page or Calendly),
which creates the Google Meet. When they reply with a time instead, log it here."""
from __future__ import annotations

import datetime as dt
import json
import os
import uuid
from pathlib import Path

from builder.build import lead_key, list_builds, site_slug
from scanner.chains import drop_franchises

ROOT = Path(__file__).resolve().parent.parent
REPORTS = ROOT / "reports"
FOLLOW_UP_DAYS = 5
NO_SITE = ("no_site", "social_only", "ordering_only", "directory_site", "down", "parked")
STAGES = [("found", "Strong leads"), ("built", "Site built"), ("drafted", "Email drafted"), ("sent", "Emailed"),
          ("replied", "Replied"), ("meeting", "Meeting"), ("won", "Won"), ("not_interested", "Not interested")]


def _when(s: str) -> dt.datetime | None:
    try:
        return dt.datetime.fromisoformat(s) if s else None
    except ValueError:
        return None


def _status_time(e: dict, status: str) -> dt.datetime | None:
    for h in reversed(e.get("history") or []):
        if h.get("status") == status:
            return _when(h.get("at", ""))
    return None


def scans() -> list[Path]:
    return sorted((d for d in REPORTS.iterdir() if (d / "leads.json").exists()), key=lambda d: d.stat().st_mtime,
                  reverse=True) if REPORTS.exists() else []


def plan(now: dt.datetime | None = None, max_new: int = 8) -> dict:
    now = now or dt.datetime.now()
    tasks, meetings, counts = [], [], {k: 0 for k, _ in STAGES}
    for d in scans():
        try:
            data = drop_franchises(json.loads((d / "leads.json").read_text()))
        except (json.JSONDecodeError, OSError):
            continue
        st_file = d / "status.json"
        status = json.loads(st_file.read_text()) if st_file.exists() else {}
        builds = list_builds(d.name)
        label = (data.get("meta") or {}).get("location") or d.name
        for a in data.get("results", []):
            k, r = lead_key(a), a["restaurant"]
            if (status.get(k) or {}).get("status") in ("skip", "not_interested"):
                continue
            b = builds.get(k)
            e = (b or {}).get("email")
            base = {"scan_id": d.name, "scan": label, "key": k, "name": r["name"], "slug": (b or {}).get("slug") or site_slug(a),
                    "opportunity": a.get("opportunity", 0)}
            if not b:
                if a.get("opportunity", 0) >= 60 and a.get("site_status") in NO_SITE + ("has_site",):
                    counts["found"] += 1
                    tasks.append({**base, "kind": "build", "rank": 50 + a["opportunity"] / 10,
                                  "title": f"Build a site for {r['name']}",
                                  "why": f"Opportunity {a['opportunity']}: {(a.get('missing') or ['strong lead'])[0]}"})
                continue
            if not e:
                counts["built"] += 1
                tasks.append({**base, "kind": "draft", "rank": 70, "title": f"Draft the email for {r['name']}",
                              "why": f"Site built ({b['new']['score']}/100); no email yet"})
                continue
            s = e.get("status", "draft")
            counts["drafted" if s == "draft" else s] = counts.get("drafted" if s == "draft" else s, 0) + 1
            if s == "draft":
                tasks.append({**base, "kind": "send", "rank": 80, "title": f"Send the email to {r['name']}",
                              "why": "Drafted and waiting for you" + ("" if e.get("to") else " (find their email or contact form)"),
                              "email": {k: e.get(k, "") for k in ("to", "subject", "body")}})
            elif s == "sent":
                sent = _status_time(e, "sent") or _when(e.get("edited", ""))
                days = (now - sent).days if sent else 0
                if days >= FOLLOW_UP_DAYS and not e.get("followed_up"):
                    tasks.append({**base, "kind": "follow_up", "rank": 85, "title": f"Follow up with {r['name']}",
                                  "why": f"Emailed {days} days ago, no reply yet", "follow_up": follow_up(b, e)})
            elif s == "replied":
                tasks.append({**base, "kind": "reply", "rank": 95, "title": f"Answer {r['name']} and book the call",
                              "why": "They replied"})
            elif s == "meeting" and e.get("meeting"):
                m = e["meeting"]
                when = _when(m.get("when", ""))
                meetings.append({**base, **m, "past": bool(when and when < now)})
                if when and now <= when <= now + dt.timedelta(days=1):
                    tasks.append({**base, "kind": "prep", "rank": 100, "title": f"Google Meet with {r['name']} at {when:%-I:%M %p}",
                                  "why": "Open their change report and preview before the call"})
                elif when and when < now and not m.get("outcome"):
                    tasks.append({**base, "kind": "outcome", "rank": 90, "title": f"How did the call with {r['name']} go?",
                                  "why": "Mark it won or not interested, or book a follow-up"})
    builds_todo = sorted((t for t in tasks if t["kind"] == "build"), key=lambda t: -t["rank"])[:max_new]
    tasks = [t for t in tasks if t["kind"] != "build"] + builds_todo
    tasks.sort(key=lambda t: -t["rank"])
    meetings.sort(key=lambda m: m.get("when", ""))
    return {"tasks": tasks, "meetings": meetings, "pipeline": [{"stage": k, "label": l, "count": counts.get(k, 0)} for k, l in STAGES],
            "follow_up_days": FOLLOW_UP_DAYS}


def follow_up(b: dict, e: dict) -> dict:
    """A short, polite second email; the same thread, so reuse the subject."""
    name = b["name"]
    first = e.get("body", "").split("\n\n")[0]
    sign = e.get("body", "").split("Thanks,", 1)[-1] if "Thanks," in e.get("body", "") else ""
    body = (f"{first}\n\nJust bumping this in case it got buried. I put together a preview of a new website for {name} "
            f"and I'd love to show it to you; it only takes 15 minutes on Google Meet, or a quick phone call. If now's not a good time, no worries "
            f"at all.\n\nThanks,{sign}")
    return {"subject": "Re: " + e.get("subject", ""), "body": body}


# ---------------------------------------------------------------- meetings
def meet_url() -> str:
    """Your Google Meet link (SCOUT_MEET_URL; older setups saved it as SCOUT_ZOOM_URL)."""
    return (os.environ.get("SCOUT_MEET_URL") or os.environ.get("SCOUT_ZOOM_URL") or "").strip()


def book(scan_id: str, slug: str, when: str, minutes: int = 20, notes: str = "") -> dict:
    from mailer.draft import site_dir
    f = site_dir(scan_id, slug) / "email.json"
    e = json.loads(f.read_text()) if f.exists() else {"status": "draft", "subject": "", "body": "", "history": []}
    start = dt.datetime.fromisoformat(when)
    e["status"] = "meeting"
    e["meeting"] = {"when": start.isoformat(timespec="minutes"), "minutes": int(minutes), "notes": notes[:2000],
                    "meet": meet_url(), "uid": e.get("meeting", {}).get("uid") or uuid.uuid4().hex}
    e.setdefault("history", []).append({"status": "meeting", "at": dt.datetime.now().isoformat(timespec="seconds")})
    f.write_text(json.dumps(e, indent=1), encoding="utf-8")
    from team.activity import log as feed
    feed("planner", f"Booked a Google Meet with {slug.rsplit('-', 1)[0].replace('-', ' ').title()} for {start:%a %b %-d, %-I:%M %p}", "done")
    return e


def set_outcome(scan_id: str, slug: str, outcome: str) -> dict:
    from mailer.draft import site_dir
    f = site_dir(scan_id, slug) / "email.json"
    e = json.loads(f.read_text())
    if outcome in ("won", "not_interested"):
        e["status"] = outcome
    if e.get("meeting"):
        e["meeting"]["outcome"] = outcome
    e.setdefault("history", []).append({"status": outcome, "at": dt.datetime.now().isoformat(timespec="seconds")})
    f.write_text(json.dumps(e, indent=1), encoding="utf-8")
    from team.activity import log as feed
    feed("planner", f"{slug.rsplit('-', 1)[0].replace('-', ' ').title()}: {'won!' if outcome == 'won' else 'not interested'}", "done")
    return e


def mark_followed_up(scan_id: str, slug: str) -> dict:
    from mailer.draft import site_dir
    f = site_dir(scan_id, slug) / "email.json"
    e = json.loads(f.read_text())
    e["followed_up"] = dt.datetime.now().isoformat(timespec="seconds")
    f.write_text(json.dumps(e, indent=1), encoding="utf-8")
    return e


def _ics_text(s: str) -> str:
    return s.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


def ics(scan_id: str, slug: str) -> str:
    """A calendar invite for the meeting, with the Google Meet link and prep notes."""
    from mailer.draft import site_dir
    d = site_dir(scan_id, slug)
    b = json.loads((d / "build.json").read_text())
    m = json.loads((d / "email.json").read_text())["meeting"]
    start = dt.datetime.fromisoformat(m["when"])
    end = start + dt.timedelta(minutes=m.get("minutes", 20))
    old = b["old"]
    prep = [f"Website walkthrough with {b['name']}",
            f"Their web presence today: {old.get('status')}" + (f", score {old['score']}/100" if old.get("status") in ("has_site", "directory_site") else ""),
            f"New site scores {b['new']['score']}/100",
            "Main changes: " + "; ".join(c["change"] for c in b.get("changes", [])[:4]),
            f"Phone: {(b.get('facts') or {}).get('phone', '')}",
            "Price: $400-600 one-time (see playbook.md); optional monthly hosting and updates",
            f"Preview: http://localhost:8765/reports/{scan_id}/sites/{slug}/index.html",
            f"Change report: http://localhost:8765/reports/{scan_id}/sites/{slug}/report.html"]
    if m.get("notes"):
        prep.append("Notes: " + m["notes"])
    fmt = "%Y%m%dT%H%M%S"
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Restaurant Scout//EN", "BEGIN:VEVENT",
             f"UID:{m['uid']}@restaurant-scout", f"DTSTAMP:{dt.datetime.now(dt.timezone.utc):%Y%m%dT%H%M%SZ}",
             f"DTSTART:{start:{fmt}}", f"DTEND:{end:{fmt}}",
             f"SUMMARY:{_ics_text('Google Meet: ' + b['name'] + ' website')}",
             f"DESCRIPTION:{_ics_text(chr(10).join(prep))}"]
    link = m.get("meet") or m.get("zoom")   # meetings booked before the switch saved a Zoom link
    if link:
        lines += [f"LOCATION:{_ics_text(link)}", f"URL:{link}"]
    lines += ["BEGIN:VALARM", "TRIGGER:-PT30M", "ACTION:DISPLAY", "DESCRIPTION:Google Meet in 30 minutes", "END:VALARM",
              "END:VEVENT", "END:VCALENDAR"]
    return "\r\n".join(lines) + "\r\n"
