"""Watch Gmail for what happens after you press Send, and hand it to the right bot.

Every few minutes (and on "Check replies now"), for each restaurant you emailed:
  1. Sent?  Finds your email in Sent Mail, so it's marked sent without you clicking anything.
  2. Bounced?  A delivery failure flags the address so you can find another way to reach them.
  3. Replied?  Reads only mail from their address (or their own domain) after your email, and works out what
     they want: interested, a time for the call, a question, not interested, unsubscribe, or an auto-reply.
Then: unsubscribe and "no thanks" close the lead (no follow-ups, ever: the law requires it). A proposed time is
checked against your Google Calendar and pencilled in. Anything else becomes a task for you with a suggested
answer (written by Claude with an Anthropic key) that includes your open times and Meet link. You still send it.
If you answer in Gmail yourself, that's noticed too and the task clears.
Read-only: nothing here sends, deletes or changes any email."""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import threading
from email.utils import parseaddr

from . import google
from .draft import MODEL, PLAYBOOK, claude_ready, profile, site_dir

FREE_MAIL = {"gmail.com", "yahoo.com", "hotmail.com", "outlook.com", "icloud.com", "aol.com", "live.com", "msn.com",
             "me.com", "comcast.net", "att.net", "sbcglobal.net", "verizon.net", "ymail.com", "protonmail.com", "qq.com", "163.com"}
KINDS = ["interested", "time_proposed", "question", "not_interested", "unsubscribe", "auto_reply", "other"]
LABEL = {"interested": "interested", "time_proposed": "suggested a time", "question": "has a question",
         "not_interested": "not interested", "unsubscribe": "asked not to be emailed", "auto_reply": "auto-reply", "other": "replied"}
_lock = threading.Lock()
STATE = {"last": "", "error": "", "running": False}


# ---------------------------------------------------------------- understanding a reply
def _rules(text: str) -> dict:
    t = text.lower()
    if re.search(r"unsubscribe|remove me|stop emailing|don'?t (email|contact)|do not (email|contact)", t):
        k = "unsubscribe"
    elif re.search(r"out of (the )?office|auto.?reply|automatic reply|on vacation|away until", t):
        k = "auto_reply"
    elif re.search(r"not interested|no thanks|no thank you|we'?re (all )?set|already have|not at this time|pass\b", t):
        k = "not_interested"
    elif re.search(r"\b(mon|tues|wednes|thurs|fri|satur|sun)day\b|\btomorrow\b|\b\d{1,2}(:\d\d)?\s?(am|pm)\b", t):
        k = "time_proposed"
    elif "?" in t:
        k = "question"
    elif re.search(r"interested|sounds good|sure|yes|love to|let'?s|tell me more|call me", t):
        k = "interested"
    else:
        k = "other"
    return {"kind": k, "summary": text.strip().split("\n")[0][:200], "proposed_time": "", "suggested_reply": ""}


SCHEMA = {"type": "object", "additionalProperties": False, "required": ["kind", "summary", "proposed_time", "suggested_reply"],
          "properties": {"kind": {"type": "string", "enum": KINDS},
                         "summary": {"type": "string", "description": "One sentence for the boss: what they said and want."},
                         "proposed_time": {"type": "string", "description": "If they named a specific time for the call: "
                                           "ISO 8601 local time like 2026-12-10T15:30, resolved against 'today'. Else empty."},
                         "suggested_reply": {"type": "string", "description": "The boss's answer, ready to paste. Empty for "
                                             "unsubscribe and auto_reply."}}}


def _claude(b: dict, e: dict, msg: dict, slots: list[str], free: bool | None) -> dict:
    import anthropic
    prof = profile()
    system = (PLAYBOOK.read_text(encoding="utf-8") + "\n\n## Your job\n"
              "A restaurant replied to the boss's outreach email. Classify the reply, summarize it in one sentence, pull out "
              "any specific time they proposed for the call, and write the boss's answer. The answer: short, warm, plain "
              "text, first person, from the boss; answer their question using only the facts given; for interest, offer "
              "the open times given (or confirm their time if it's free) for a 15-minute Google Meet, or a phone call if "
              "they prefer, and include the Meet link or booking link if given; for 'not interested', a one-line thank you "
              "that leaves the door open. Never mention price unless they asked; if they did, the playbook range. Sign off "
              "'Thanks,' then the boss's first name. No subject line.")
    facts = {"today": dt.datetime.now().strftime("%A %Y-%m-%d %H:%M"), "restaurant": b["name"], "your_email": e.get("body", "")[:2500],
             "their_reply": msg["text"] or msg["snippet"], "open_times": slots,
             "their_time_is_free_on_calendar": free, "meet_link": (e.get("meeting") or {}).get("meet") or "",
             "booking_link": prof.get("calendar", ""), "preview_score": b["new"]["score"],
             "boss_name": prof.get("name", ""), "phone": prof.get("phone", "")}
    resp = anthropic.Anthropic().beta.messages.create(
        model=MODEL, max_tokens=3000, betas=["server-side-fallback-2026-07-01"], fallbacks="default",
        system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
        output_config={"effort": "medium", "format": {"type": "json_schema", "schema": SCHEMA}},
        messages=[{"role": "user", "content": json.dumps(facts, ensure_ascii=False, indent=1)}])
    if resp.stop_reason in ("refusal", "max_tokens"):
        raise RuntimeError(resp.stop_reason)
    return json.loads(next(x.text for x in resp.content if x.type == "text"))


def _template_reply(b: dict, kind: str, slots: list[str]) -> str:
    prof, first = profile(), (profile().get("name") or "").split(" ")[0]
    meet = " on Google Meet" + (f" ({prof['calendar']})" if prof.get("calendar") else "")
    times = "\n".join(f"- {s}" for s in slots)
    if kind == "not_interested":
        return f"Thanks for letting me know, and no problem at all. If anything changes, I'm happy to help.\n\nThanks,\n{first}"
    if kind in ("unsubscribe", "auto_reply"):
        return ""
    from .draft import short_name
    q = "Good question, and I'll cover that and anything else you'd like to know. " if kind == "question" else ""
    return (f"Thanks for getting back to me! {q}I'd love to walk you through the preview for {short_name(b['name'])}; it takes about "
            f"15 minutes{meet}, or I can call you if that's easier. Would one of these work?\n{times}\n\n"
            f"If not, just send me a time that suits you.\n\nThanks,\n{first}")


def understand(b: dict, e: dict, msg: dict) -> dict:
    from planner.plan import is_free, open_slots
    slots = [s.strftime("%A %b %-d at %-I:%M %p") for s in open_slots(3)]
    out = _rules(msg["text"] or msg["snippet"])
    how = "rules"
    ok, _ = claude_ready()
    if ok:
        try:
            free = None
            out = _claude(b, e, msg, slots, free)
            if out.get("proposed_time"):   # check the calendar, then let Claude answer knowing whether it's free
                free = is_free(dt.datetime.fromisoformat(out["proposed_time"]))
                if free is not None:
                    out = {**_claude(b, e, msg, slots, free), "proposed_time": out["proposed_time"]}
            how = "Claude"
        except Exception:
            pass
    if not out.get("suggested_reply"):
        out["suggested_reply"] = _template_reply(b, out["kind"], slots)
    out["how"], out["slots"] = how, slots
    return out


# ---------------------------------------------------------------- the check
def _addr(s: str) -> str:
    return parseaddr(s)[1].lower()


def _me() -> str:
    return (os.environ.get("GOOGLE_ACCOUNT_EMAIL") or "").lower()


def _after(e: dict) -> str:
    t = e.get("drafted") or e.get("first_draft", {}).get("at") or ""
    try:
        return dt.datetime.fromisoformat(t).strftime("%Y/%m/%d") if t else "2026/01/01"
    except ValueError:
        return "2026/01/01"


def check_one(scan_id: str, b: dict, e: dict) -> list[str]:
    """Look up one restaurant's mail. Updates email.json and returns notes for the feed."""
    to = (e.get("to") or "").strip().lower()
    if not to or "@" not in to:
        return []
    name, notes, changed = b["name"], [], False
    dom = to.split("@", 1)[1]
    after = _after(e)
    # 1. sent?
    if not e.get("sent_msg"):
        ids = google.search(f"in:sent to:{to} after:{after}", 5)
        if ids:
            m = google.message(ids[-1])
            e["sent_msg"], e["sent_thread"], e["sent_at"] = m["id"], m["thread"], m["at"]
            if e.get("status", "draft") == "draft":
                e["status"] = "sent"
                e.setdefault("history", []).append({"status": "sent", "at": m["at"], "by": "Gmail"})
                notes.append(("writer", f"Saw your email to {name} in Sent Mail: marked it sent. Follow-up due in 5 days if they're quiet."))
            changed = True
    if not e.get("sent_msg"):
        return notes
    # 2. bounced?
    if not e.get("bounced"):
        ids = google.search(f"from:mailer-daemon {to} after:{after}", 3)
        if ids:
            e["bounced"] = google.message(ids[0])["at"]
            notes.append(("planner", f"Your email to {name} bounced ({to}). Find another address, their contact form or call."))
            changed = True
    # 3. replies: in your thread, or from their address/domain
    seen = {r["id"] for r in e.get("replies", [])}
    cands = google.thread(e["sent_thread"]) if e.get("sent_thread") else []
    q = f"from:{to}" if dom in FREE_MAIL else f"from:{dom}"   # the owner may answer from another address at their domain
    cands += [google.message(i) for i in google.search(f"{q} after:{after} -in:sent", 10) if i not in {c['id'] for c in cands}]
    me = _me()
    cands.sort(key=lambda m: m["at"])
    for m in cands:
        frm = _addr(m["from"])
        if m["id"] in seen or m["at"] < e["sent_at"] or "SENT" in m["labels"] or (me and frm == me) or "mailer-daemon" in frm:
            continue
        info = understand(b, e, m)
        r = {"id": m["id"], "thread": m["thread"], "at": m["at"], "from": m["from"], "subject": m["subject"],
             "text": (m["text"] or m["snippet"])[:3000], "link": google.thread_link(m["thread"]), "handled": "", **info}
        e.setdefault("replies", []).append(r)
        changed = True
        k = r["kind"]
        if k == "auto_reply":
            notes.append(("planner", f"{name} sent an auto-reply (out of office?). Keeping the follow-up timer."))
            r["handled"] = "auto-reply"
            continue
        if k in ("unsubscribe", "not_interested"):
            e["status"] = "not_interested"
            if k == "unsubscribe":
                e["do_not_contact"] = True
            e.setdefault("history", []).append({"status": "not_interested", "at": m["at"], "by": "reply"})
            from .publish import unpublish
            down = unpublish(scan_id, b["slug"])
            notes.append(("manager", f"{name} {LABEL[k]}. Closed the lead" + (" and marked them do-not-contact" if k == "unsubscribe" else "")
                          + ("; took their preview offline." if down else ".")))
            if k == "unsubscribe":
                r["handled"] = "closed"
            continue
        if e.get("status") in ("draft", "sent"):
            e["status"] = "replied"
            e.setdefault("history", []).append({"status": "replied", "at": m["at"], "by": "reply"})
        if k == "time_proposed" and r.get("proposed_time"):
            from planner.plan import book, is_free
            try:
                when = dt.datetime.fromisoformat(r["proposed_time"])
            except ValueError:
                when = None
            if when and when > dt.datetime.now() and is_free(when) is not False:
                f = site_dir(scan_id, b["slug"]) / "email.json"
                f.write_text(json.dumps(e, indent=1), encoding="utf-8")   # book() reads and extends it
                e = book(scan_id, b["slug"], when.isoformat(timespec="minutes"), 20,
                         f"They proposed this time by email: {r['summary']}", needs_confirm=True)
                r = e["replies"][-1]
                notes.append(("planner", f"{name} suggested {when:%a %b %-d, %-I:%M %p}: it's free, so I pencilled it in. "
                              "Send them the confirmation from your Plan tab."))
                changed = True
                continue
        notes.append(("planner", f"{name} replied: {r['summary']} I drafted your answer; it's at the top of your Plan."))
    # 4. did you already answer in Gmail?  (your message in the thread after their reply)
    for r in e.get("replies", []):
        if r["handled"]:
            continue
        try:
            msgs = google.thread(r["thread"])
        except Exception:
            continue
        mine = [x for x in msgs if ("SENT" in x["labels"] or (me and _addr(x["from"]) == me)) and x["at"] > r["at"]]
        if mine:
            r["handled"] = mine[-1]["at"]
            if (e.get("meeting") or {}).get("needs_confirm"):
                e["meeting"]["needs_confirm"] = False
            notes.append(("planner", f"You answered {name} in Gmail. Cleared it from your list."))
            changed = True
    if changed:
        (site_dir(scan_id, b["slug"]) / "email.json").write_text(json.dumps(e, indent=1), encoding="utf-8")
    return notes


def check() -> dict:
    """Check every emailed restaurant. Safe to call from the background loop and the button at the same time."""
    from builder.build import list_builds
    from planner.plan import scans, sync_calendar
    from team.activity import log as feed
    if not google.connected():
        return {"ok": False, "error": "Google account not connected"}
    if not _lock.acquire(blocking=False):
        return {"ok": True, "busy": True, "last": STATE["last"]}
    STATE["running"] = True
    notes, n = [], 0
    try:
        for d in scans():
            for b in list_builds(d.name).values():
                e = b.get("email")
                if not e or e.get("status") in ("won",) or not e.get("to"):
                    continue
                n += 1
                try:
                    notes += check_one(d.name, b, e)
                except google.NotConnected:
                    raise
                except Exception as err:
                    notes.append(("planner", f"Couldn't check mail for {b['name']}: {str(err)[:100]}"))
        cal = sync_calendar()
        STATE.update(last=dt.datetime.now().isoformat(timespec="seconds"), error="")
    except google.NotConnected as err:
        STATE["error"] = str(err)
        return {"ok": False, "error": str(err)}
    finally:
        STATE["running"] = False
        _lock.release()
    for agent, text in notes:
        feed(agent, text, "mail")
    return {"ok": True, "checked": n, "notes": [t for _, t in notes] + cal, "last": STATE["last"]}
