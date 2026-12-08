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
    built_total = 0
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
            if b:
                built_total += 1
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
                              "why": "Drafted and waiting for you" + ("" if e.get("to") else
                                     f" · {e.get('contact_note') or ((b.get('contact') or {}).get('note')) or 'no email address yet'}"),
                              "email": {k: e.get(k, "") for k in ("to", "subject", "body")},
                              "marker": e.get("contact_marker") or ("" if e.get("to") else "No email found")})
            elif s == "sent" and e.get("bounced"):
                tasks.append({**base, "kind": "bounce", "rank": 88, "title": f"Your email to {r['name']} bounced",
                              "why": f"{e.get('to')} doesn't work: find another address, their contact form, or call"})
            elif s == "sent":
                sent = _status_time(e, "sent") or _when(e.get("edited", ""))
                days = (now - sent).days if sent else 0
                if days >= FOLLOW_UP_DAYS and not e.get("followed_up") and not e.get("do_not_contact"):
                    tasks.append({**base, "kind": "follow_up", "rank": 85, "title": f"Follow up with {r['name']}",
                                  "why": f"Emailed {days} days ago, no reply yet", "follow_up": follow_up(b, e)})
            elif s == "replied":
                open_r = [x for x in e.get("replies", []) if not x.get("handled")]
                if open_r:
                    x = open_r[-1]
                    tasks.append({**base, "kind": "reply", "rank": 96, "title": f"Answer {r['name']}: {x.get('summary', 'they replied')}",
                                  "why": f"Replied {x['at'][:16].replace('T', ' ')}" + (" · answer drafted by Claude" if x.get("how") == "Claude" else " · answer drafted"),
                                  "reply": {k: x.get(k, "") for k in ("text", "suggested_reply", "link", "kind", "slots")}})
                else:
                    tasks.append({**base, "kind": "reply", "rank": 95, "title": f"Book the call with {r['name']}",
                                  "why": "They replied; once they pick a time, book it here"})
            elif s == "meeting" and e.get("meeting"):
                m = e["meeting"]
                when = _when(m.get("when", ""))
                meetings.append({**base, **m, "past": bool(when and when < now)})
                if m.get("needs_confirm"):
                    x = next((y for y in reversed(e.get("replies", [])) if not y.get("handled")), {})
                    tasks.append({**base, "kind": "confirm", "rank": 97,
                                  "title": f"Confirm the call with {r['name']} for {when:%a %b %-d, %-I:%M %p}" if when else f"Confirm the call with {r['name']}",
                                  "why": "They suggested this time and it's free on your calendar: send the confirmation",
                                  "reply": {k: x.get(k, "") for k in ("text", "suggested_reply", "link", "kind", "slots")}})
                elif when and now <= when <= now + dt.timedelta(days=1):
                    tasks.append({**base, "kind": "prep", "rank": 100, "title": f"Google Meet with {r['name']} at {when:%-I:%M %p}",
                                  "why": "Open their change report and preview before the call"})
                elif when and when < now and not m.get("outcome"):
                    tasks.append({**base, "kind": "outcome", "rank": 90, "title": f"How did the call with {r['name']} go?",
                                  "why": "Mark it won or not interested, or book a follow-up"})
    # Sender details first: without them nothing can be drafted, and drafts made without them have blanks
    from mailer.draft import SENDER_MESSAGE, has_blanks, sender_missing
    missing = sender_missing()
    blanks = [t for t in tasks if t["kind"] == "send" and has_blanks({**t.get("email", {}), "status": "draft"})]
    for t in blanks:
        t.update(blanks=True, why=f"Has blanks ([your name] / [your mailing address]): redraft before sending · {t['why']}")
    if missing and any(t["kind"] in ("draft", "send") for t in tasks):
        n_draft = sum(t["kind"] == "draft" for t in tasks)
        tasks.append({"kind": "settings", "rank": 99, "scan_id": "", "scan": "Settings", "key": "", "slug": "", "name": "",
                      "title": SENDER_MESSAGE,
                      "why": f"Missing {', '.join(missing)}. Required in every sales email (CAN-SPAM)"
                             + (f"; {n_draft} site{'s' if n_draft != 1 else ''} waiting for an email" if n_draft else "")
                             + (f"; {len(blanks)} draft{'s' if len(blanks) != 1 else ''} with blanks to redraft" if blanks else "")})
    builds_todo = sorted((t for t in tasks if t["kind"] == "build"), key=lambda t: -t["rank"])[:max_new]
    tasks = [t for t in tasks if t["kind"] != "build"] + builds_todo
    tasks.sort(key=lambda t: -t["rank"])
    meetings.sort(key=lambda m: m.get("when", ""))
    return {"tasks": tasks, "meetings": meetings, "built_total": built_total,
            "sender_missing": missing, "sender_message": SENDER_MESSAGE if missing else "", "blank_drafts": len(blanks),
            "pipeline": [{"stage": k, "label": l, "count": counts.get(k, 0)} for k, l in STAGES],
            "follow_up_days": FOLLOW_UP_DAYS}


def stage_of(b: dict | None) -> str:
    if not b:
        return "found"
    e = b.get("email")
    if not e:
        return "built"
    s = e.get("status", "draft")
    return "drafted" if s == "draft" else s


def stage_items(stage: str, limit: int = 60) -> dict:
    """The leads behind one pipeline bubble, with what the boss needs to act on them.
    'built' lists every site built (whatever happened after), since that's the page of all our sites."""
    if stage not in {k for k, _ in STAGES}:
        raise ValueError("Unknown stage")
    from mailer import publish
    from mailer.draft import has_blanks
    items = []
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
            b = builds.get(k)
            st = (status.get(k) or {}).get("status")
            here = stage_of(b)
            if st == "not_interested" or ((b or {}).get("email") or {}).get("status") == "not_interested":
                here = "not_interested"
            elif st == "skip":
                continue
            if stage == "found":
                if b or here != "found" or a.get("opportunity", 0) < 60 or a.get("site_status") not in NO_SITE + ("has_site",):
                    continue
            elif stage == "built":
                if not b:
                    continue
            elif here != stage:
                continue
            item = {"scan_id": d.name, "scan": label, "key": k, "name": r["name"], "stage": here,
                    "address": r.get("address", ""), "phone": r.get("phone", ""), "website": r.get("website", ""),
                    "opportunity": a.get("opportunity", 0), "site_status": a.get("site_status", ""),
                    "missing": (a.get("missing") or [])[:4]}
            if b:
                slug = b["slug"]
                base_url = f"/reports/{d.name}/sites/{slug}"
                checks = b["new"].get("checks") or []
                item.update({
                    "slug": slug, "built": b.get("built", ""), "layout": b.get("layout", ""),
                    "theme": (b.get("theme") or {}).get("name", ""),
                    "old_score": b["old"].get("score", 0), "old_status": b["old"].get("status", ""), "old_url": b["old"].get("url", ""),
                    "new_score": b["new"].get("score", 0),
                    "site_url": f"{base_url}/index.html", "report_url": f"{base_url}/report.html",
                    "preview_link": publish.link_for(d.name, slug),
                    "changes": [{x: c.get(x, "") for x in ("title", "change", "why", "severity")} for c in b.get("changes") or []],
                    "todo": b.get("todo") or [],
                    "checks_failed": [{"title": c.get("title", ""), "status": c.get("status", ""), "missing": c.get("missing", "")}
                                      for c in checks if c.get("status") in ("fail", "warn")][:12],
                    "checks_manual": sum(c.get("status") == "manual" for c in checks),
                    "checks_total": len(checks),
                    "contact": b.get("contact") or {},
                })
                e = b.get("email")
                if e:
                    item["email"] = {x: e.get(x) for x in ("to", "subject", "body", "status", "edited", "preview", "bounced",
                                                            "meeting", "do_not_contact", "to_source", "to_confidence", "contact_marker")}
                    item["blanks"] = has_blanks(e)
                    item["email"]["contact_note"] = e.get("contact_note") or (b.get("contact") or {}).get("note", "")
                    item["email"]["replies"] = [{x: y.get(x, "") for x in ("at", "summary", "kind", "text", "handled")}
                                                for y in e.get("replies") or []]
            items.append(item)
    if stage == "found":
        items.sort(key=lambda i: -i["opportunity"])
    else:
        items.sort(key=lambda i: i.get("built", ""), reverse=True)
    from mailer.draft import SENDER_MESSAGE, sender_missing
    missing = sender_missing()
    return {"stage": stage, "label": dict(STAGES)[stage], "items": items[:limit], "total": len(items),
            "sender_missing": missing, "sender_message": SENDER_MESSAGE if missing else "",
            "blank_drafts": sum(bool(i.get("blanks")) for i in items),
            "from_email": os.environ.get("SCOUT_FROM_EMAIL", "")}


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


CALL_TIMES = [(14, 30), (15, 0), (15, 30), (16, 0)]   # between lunch and dinner service, when owners can talk


def open_slots(n: int = 3, minutes: int = 20, now: dt.datetime | None = None) -> list[dt.datetime]:
    """The next few afternoon times (Tue-Fri) for a call, skipping anything busy on your Google Calendar if connected."""
    from mailer import google
    now = now or dt.datetime.now()
    day0 = (now + dt.timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    cands = [day0 + dt.timedelta(days=k, hours=h, minutes=mi) for k in range(10) for h, mi in CALL_TIMES
             if (day0 + dt.timedelta(days=k)).weekday() in (1, 2, 3, 4)]
    taken = []
    if google.connected() and cands:
        try:
            taken = google.busy(cands[0], cands[-1] + dt.timedelta(minutes=minutes))
        except Exception:
            taken = []
    out, days = [], set()
    for c in cands:
        if any(a < c + dt.timedelta(minutes=minutes) and c < b for a, b in taken) or c.date() in days:
            continue
        out.append(c)
        days.add(c.date())   # one option per day reads better than three on the same afternoon
        if len(out) >= n:
            break
    return out


def is_free(start: dt.datetime, minutes: int = 20) -> bool | None:
    """True/False from your Google Calendar, None if it isn't connected."""
    from mailer import google
    if not google.connected():
        return None
    try:
        return not google.busy(start, start + dt.timedelta(minutes=minutes))
    except Exception:
        return None


def book(scan_id: str, slug: str, when: str, minutes: int = 20, notes: str = "", needs_confirm: bool = False,
         send_invite: bool = False) -> dict:
    from mailer import google
    from mailer.draft import site_dir
    d = site_dir(scan_id, slug)
    f = d / "email.json"
    e = json.loads(f.read_text()) if f.exists() else {"status": "draft", "subject": "", "body": "", "history": []}
    start = dt.datetime.fromisoformat(when)
    prev = e.get("meeting") or {}
    e["status"] = "meeting"
    e["meeting"] = {"when": start.isoformat(timespec="minutes"), "minutes": int(minutes), "notes": notes[:2000],
                    "meet": prev.get("meet") or meet_url(), "uid": prev.get("uid") or uuid.uuid4().hex,
                    "needs_confirm": needs_confirm, "event_id": prev.get("event_id", ""), "event_link": prev.get("event_link", "")}
    name = slug.rsplit("-", 1)[0].replace("-", " ").title()
    cal = ""
    if google.connected():   # put it on your Google Calendar, with its own Meet link
        try:
            b = json.loads((d / "build.json").read_text())
            name = b["name"]
            m = e["meeting"]
            if m["event_id"]:
                ev = google.move_event(m["event_id"], start, int(minutes))
            else:
                ev = google.create_event(f"Google Meet: {b['name']} website", start, int(minutes),
                                         "\n".join(prep_notes(scan_id, slug, b, m)), e.get("to", ""), send_invite)
            m.update(event_id=ev["id"], event_link=ev["link"], meet=ev["meet"] or m["meet"])
            cal = " and added it to your Google Calendar" + (" with a Meet link" if ev["meet"] else "")
        except Exception as err:
            cal = f" (couldn't add it to Google Calendar: {str(err)[:80]})"
    e.setdefault("history", []).append({"status": "meeting", "at": dt.datetime.now().isoformat(timespec="seconds")})
    f.write_text(json.dumps(e, indent=1), encoding="utf-8")
    from team.activity import log as feed
    feed("planner", f"{'Pencilled in' if needs_confirm else 'Booked'} a Google Meet with {name} for {start:%a %b %-d, %-I:%M %p}{cal}", "done")
    return e


def sync_calendar() -> list[str]:
    """Follow changes you make in Google Calendar: a moved event moves the meeting, a deleted one cancels it."""
    from mailer import google
    from mailer.draft import site_dir
    from team.activity import log as feed
    if not google.connected():
        return []
    notes = []
    for mt in plan()["meetings"]:
        if not mt.get("event_id") or mt.get("outcome"):
            continue
        try:
            ev = google.get_event(mt["event_id"])
        except Exception:
            continue
        f = site_dir(mt["scan_id"], mt["slug"]) / "email.json"
        e = json.loads(f.read_text())
        m = e.get("meeting") or {}
        if not ev or ev.get("status") == "cancelled":
            e["status"] = "replied"
            m["cancelled"] = dt.datetime.now().isoformat(timespec="seconds")
            m["event_id"] = ""
            notes.append(f"The call with {mt['name']} was removed from your calendar, so it's back to 'replied' to rebook")
        elif ev.get("start") and ev["start"].isoformat(timespec="minutes") != m.get("when"):
            m["when"] = ev["start"].isoformat(timespec="minutes")
            notes.append(f"The call with {mt['name']} moved to {ev['start']:%a %b %-d, %-I:%M %p} (changed in your calendar)")
        else:
            continue
        e["meeting"] = m
        f.write_text(json.dumps(e, indent=1), encoding="utf-8")
    for n in notes:
        feed("planner", n, "done")
    return notes


def set_outcome(scan_id: str, slug: str, outcome: str) -> dict:
    from mailer.draft import site_dir
    f = site_dir(scan_id, slug) / "email.json"
    e = json.loads(f.read_text())
    if outcome in ("won", "not_interested"):
        e["status"] = outcome
    if outcome == "not_interested":
        from mailer.publish import unpublish
        unpublish(scan_id, slug)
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


def prep_notes(scan_id: str, slug: str, b: dict, m: dict) -> list[str]:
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
    return prep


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
    prep = prep_notes(scan_id, slug, b, m)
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
