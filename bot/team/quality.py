"""The Manager's quality checks: before anything reaches a restaurant, it should meet the bar.

Runs on every lead, built site and email draft, free and instantly (no AI). Each problem becomes a flag
on the Manager's desk naming the bot responsible, and each bot gets a grade. Flags are advice for the
boss: nothing is changed or blocked automatically."""
from __future__ import annotations

import datetime as dt
import difflib
import json
import re
from pathlib import Path

from builder.build import lead_key, list_builds
from scanner.chains import KNOWN_RX, drop_franchises

ROOT = Path(__file__).resolve().parent.parent
REPORTS = ROOT / "reports"
HYPE = re.compile(r"\b(revolutioni[sz]e|skyrocket|game[- ]changer|guarantee[ds]?|act now|limited time|explode|10x|"
                  r"cutting[- ]edge|synerg\w*|best in class|world[- ]class)\b", re.I)
SITE_BAR = 85      # new sites should score at least this
EMAIL_MAX_WORDS = 220
FOLLOW_UP_DAYS = 5


def _flag(sev, agent, title, detail, **target):
    return {"severity": sev, "agent": agent, "title": title, "detail": detail, **target}


def check_email(e: dict, b: dict) -> list[dict]:
    t = {"scan_id": b["scan_id"], "slug": b["slug"], "key": b["key"], "name": b["name"]}
    out, body = [], e.get("body", "")
    main = body.split("If you'd rather not hear")[0]
    words = len(re.findall(r"\w+", main.split("\nThanks,")[0]))
    if "[your" in body:
        out.append(_flag("high", "writer", f"{b['name']}: email has blanks", "Your name or mailing address is missing; fill them in Settings and redraft.", **t))
    if "no thanks" not in body.lower():
        out.append(_flag("high", "writer", f"{b['name']}: no opt-out line", "Sales email needs a way to opt out (CAN-SPAM).", **t))
    if words > EMAIL_MAX_WORDS:
        out.append(_flag("medium", "writer", f"{b['name']}: email is long", f"About {words} words; the playbook says under ~170 so it reads on a phone.", **t))
    if re.search(r"\$\s?\d", main):
        out.append(_flag("medium", "writer", f"{b['name']}: price in first email", "The playbook says to talk price on the call, not in the first email.", **t))
    if HYPE.search(main):
        out.append(_flag("medium", "writer", f"{b['name']}: hype words", f"Uses '{HYPE.search(main).group(0)}'; the playbook asks for plain, friendly wording.", **t))
    from mailer.draft import ASK_RX
    if not ASK_RX.search(main):
        out.append(_flag("medium", "writer", f"{b['name']}: no call ask", "Every first email should end with the 15-minute Google Meet (or phone call) ask.", **t))
    if not e.get("to") and e.get("status", "draft") == "draft":
        note = e.get("contact_note") or (b.get("contact") or {}).get("note", "")
        if note:   # the finder looked and said how to reach them instead: a reminder, not a mistake
            out.append(_flag("low", "writer", f"{b['name']}: no email, reach them another way", note, **t))
        else:
            out.append(_flag("medium", "writer", f"{b['name']}: no address and no plan to reach them",
                             "Nobody looked for their email yet: press Find their email, or note their phone, contact form or Instagram.", **t))
    elif e.get("to") and e.get("to_confidence") == "check" and e.get("status", "draft") == "draft":
        out.append(_flag("medium", "writer", f"{b['name']}: email address not confirmed",
                         f"{e['to']} came from {e.get('to_source') or 'a web search'} and isn't clearly theirs: double-check before sending.", **t))
    if b["name"].split()[0].lower() not in main.lower() and not re.search(r"[^\x00-\x7f]", b["name"]):
        out.append(_flag("medium", "writer", f"{b['name']}: doesn't name the restaurant", "A tailored email should mention them by name.", **t))
    return out


def check_build(b: dict) -> list[dict]:
    t = {"scan_id": b["scan_id"], "slug": b["slug"], "key": b["key"], "name": b["name"]}
    out = []
    sc = b["new"]["score"]
    if sc < SITE_BAR:
        weak = [c["title"] for c in b["new"].get("checks", []) if c["status"] == "fail" and c["num"] not in (7, 8, 18)][:3]
        out.append(_flag("high" if sc < 75 else "medium", "builder", f"{b['name']}: new site scores {sc}",
                         f"Below the {SITE_BAR} bar." + (f" Still failing: {', '.join(weak)}." if weak else ""), **t))
    old = b["old"]
    if old.get("status") in ("has_site", "directory_site") and sc <= (old.get("score") or 0) + 5:
        out.append(_flag("high", "builder", f"{b['name']}: barely better than before",
                         f"Old {old.get('score')} → new {sc}. Not a convincing upgrade to pitch.", **t))
    if not b["new"].get("screenshots"):
        out.append(_flag("low", "builder", f"{b['name']}: no phone/desktop test", "The browser test was skipped; check the preview by eye before pitching.", **t))
    if (b.get("facts") or {}).get("rating") is None and not (b.get("brand") or {}).get("reviews"):
        out.append(_flag("low", "builder", f"{b['name']}: no reviews on the site", "No Google rating or reviews found to show.", **t))
    if KNOWN_RX.match(b["name"]):
        out.append(_flag("high", "scout", f"{b['name']}: looks like a chain", "Its name matches the chain list; we don't sell to chains.", **t))
    return out


def check_replies(e: dict, t: dict, now: dt.datetime, counts: dict) -> list[dict]:
    """Mistakes after you press Send: a reply left waiting, a time not confirmed, a bounce, an opt-out not honored."""
    out, name = [], t["name"]
    for r in e.get("replies") or []:
        if r.get("handled") or r.get("kind") in ("auto_reply", "unsubscribe", "not_interested"):
            continue
        counts["planner"][0] += 1
        hours = (now - dt.datetime.fromisoformat(r["at"])).total_seconds() / 3600
        if hours >= 24:
            counts["planner"][1] += 1
            out.append(_flag("high", "planner", f"{name}: reply waiting {int(hours // 24)} day(s)",
                             "They answered and haven't heard back. A fast answer is the best chance to book the call.", **t))
        elif hours >= 4:
            out.append(_flag("medium", "planner", f"{name}: reply waiting {int(hours)} hours", "Your drafted answer is in the Plan tab.", **t))
    m = e.get("meeting") or {}
    if m.get("needs_confirm") and e.get("status") == "meeting":
        out.append(_flag("medium", "planner", f"{name}: call time not confirmed", "They suggested a time; send them the confirmation.", **t))
    if e.get("bounced") and e.get("status") == "sent":
        out.append(_flag("medium", "writer", f"{name}: email bounced", f"{e.get('to')} doesn't work. Find another way to reach them.", **t))
    if e.get("do_not_contact") and e.get("status") != "not_interested":
        out.append(_flag("high", "planner", f"{name}: asked not to be emailed", "They unsubscribed but the lead is still open. Close it: the law requires it.", **t))
    return out


def run(now: dt.datetime | None = None) -> dict:
    now = now or dt.datetime.now()
    flags, emails = [], []
    counts = {"builder": [0, 0], "writer": [0, 0], "scout": [0, 0], "planner": [0, 0]}   # [checked, flagged]
    for d in (x for x in REPORTS.iterdir() if (x / "leads.json").exists()) if REPORTS.exists() else []:
        try:
            data = json.loads((d / "leads.json").read_text())
        except (json.JSONDecodeError, OSError):
            continue
        kept = drop_franchises(data)
        res = kept.get("results", [])
        counts["scout"][0] += len(res)
        blocked = [a for a in res if a.get("site_status") == "blocked"]
        if blocked:
            counts["scout"][1] += len(blocked)
            flags.append(_flag("low", "scout", f"{len(blocked)} sites need a look by hand ({(kept.get('meta') or {}).get('location', d.name)})",
                               "They block automated checks, so their grade is unknown.", scan_id=d.name))
        for k, b in list_builds(d.name).items():
            counts["builder"][0] += 1
            bf = check_build(b)
            counts["builder"][1] += bool(bf)
            flags += bf
            e = b.get("email")
            if e:
                counts["writer"][0] += 1
                ef = check_email(e, b)
                counts["writer"][1] += bool(ef)
                flags += ef
                emails.append((b, e))
                hist = e.get("history") or []
                sent = next((h["at"] for h in reversed(hist) if h.get("status") == "sent"), None)
                if e.get("status") == "sent" and sent and not e.get("followed_up"):
                    days = (now - dt.datetime.fromisoformat(sent)).days
                    counts["planner"][0] += 1
                    if days >= FOLLOW_UP_DAYS + 3:
                        counts["planner"][1] += 1
                        flags.append(_flag("medium", "planner", f"{b['name']}: follow-up overdue", f"Emailed {days} days ago with no follow-up.",
                                           scan_id=d.name, slug=b["slug"], key=k, name=b["name"]))
                m = e.get("meeting") or {}
                if m.get("when") and not m.get("outcome") and dt.datetime.fromisoformat(m["when"]) < now - dt.timedelta(days=1):
                    counts["planner"][0] += 1
                    counts["planner"][1] += 1
                    flags.append(_flag("low", "planner", f"{b['name']}: meeting outcome not recorded", "Mark it won or not interested.",
                                       scan_id=d.name, slug=b["slug"], key=k, name=b["name"]))
                flags += check_replies(e, {"scan_id": d.name, "slug": b["slug"], "key": k, "name": b["name"]}, now, counts)
    # Emails that read alike aren't tailored
    for i in range(len(emails)):
        for j in range(i + 1, len(emails)):
            (b1, e1), (b2, e2) = emails[i], emails[j]
            a = re.sub(re.escape(b1["name"]), "", e1["body"].split("If you'd rather")[0])
            c = re.sub(re.escape(b2["name"]), "", e2["body"].split("If you'd rather")[0])
            if difflib.SequenceMatcher(None, a, c).ratio() > 0.8:
                flags.append(_flag("medium", "writer", f"{b1['name']} and {b2['name']}: emails read alike",
                                   "Over 80% the same text. Each email should be tailored to its restaurant (redraft with Claude).",
                                   scan_id=b2["scan_id"], slug=b2["slug"], key=b2["key"], name=b2["name"]))
    order = {"high": 0, "medium": 1, "low": 2}
    flags.sort(key=lambda f: order[f["severity"]])

    def grade(checked, flagged, agent):
        high = sum(1 for f in flags if f["agent"] == agent and f["severity"] == "high")
        if not checked:
            return "–"
        share = flagged / checked
        g = "A" if share < .1 else "B" if share < .25 else "C" if share < .45 else "D" if share < .7 else "F"
        return "D" if high and g in "AB" and high > 2 else g
    grades = {a: grade(c, f, a) for a, (c, f) in counts.items()}
    return {"flags": flags, "grades": grades, "checked": {a: c for a, (c, _) in counts.items()},
            "summary": {s: sum(1 for f in flags if f["severity"] == s) for s in ("high", "medium", "low")}}
