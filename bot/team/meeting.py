"""Team meetings: each bot reports on its numbers, they discuss what's working and what isn't, and they
propose improvements. Proposals wait on the Ideas board until you approve or reject them; nothing changes
on its own. Approved ideas can be copied as a task for Claude Code to carry out.

With an Anthropic key, Claude plays the team and reads the real numbers, your edits and the playbook.
Without one, a rule-based version runs the same meeting from the numbers alone (free)."""
from __future__ import annotations

import datetime as dt
import json
import os
import threading
import uuid
from pathlib import Path

from . import activity, memos, metrics, quality
from .agents import AGENTS, BY_ID

ROOT = Path(__file__).resolve().parent.parent
TEAM_DIR = ROOT / "reports" / "team"
MEET_DIR = TEAM_DIR / "meetings"
IDEAS = TEAM_DIR / "proposals.json"
MODEL = "claude-opus-5-5"
_lock = threading.Lock()


# ---------------------------------------------------------------- the ideas board
def ideas() -> list[dict]:
    try:
        return json.loads(IDEAS.read_text()) if IDEAS.exists() else []
    except json.JSONDecodeError:
        return []


def _save_ideas(items: list[dict]) -> None:
    TEAM_DIR.mkdir(parents=True, exist_ok=True)
    IDEAS.write_text(json.dumps(items, indent=1, ensure_ascii=False), encoding="utf-8")


def decide(idea_id: str, decision: str, note: str = "") -> dict:
    with _lock:
        items = ideas()
        for it in items:
            if it["id"] == idea_id:
                it["status"] = decision if decision in ("approved", "rejected", "done", "proposed") else it["status"]
                it["decided"] = dt.datetime.now().isoformat(timespec="seconds")
                if note:
                    it["note"] = note[:500]
                _save_ideas(items)
                activity.log("manager", f"You {it['status']} {BY_ID.get(it['owner'], {}).get('name', it['owner'])}'s idea: {it['title']}",
                             "idea")
                return it
    raise KeyError(idea_id)


def task_prompt(it: dict) -> str:
    """An approved idea written up as a task for Claude Code (paste into a session on this project)."""
    return (f"Restaurant Scout improvement approved by the owner (proposed by {BY_ID.get(it['owner'], {}).get('name', it['owner'])} "
            f"in the {it.get('meeting', 'team')} meeting).\n\n{it['title']}\n\nWhy: {it['why']}\n\nWhat to change: {it['change']}\n\n"
            "Read CLAUDE.md and playbook.md first and keep every rule in them. Test on a saved scan in reports/ before finishing.")


# ---------------------------------------------------------------- meetings
def meetings(n: int = 20) -> list[dict]:
    if not MEET_DIR.exists():
        return []
    out = []
    for f in sorted(MEET_DIR.glob("*.json"), reverse=True)[:n]:
        try:
            out.append(json.loads(f.read_text()))
        except json.JSONDecodeError:
            continue
    return out


def last_meeting_at() -> dt.datetime | None:
    ms = meetings(1)
    return dt.datetime.fromisoformat(ms[0]["held"]) if ms else None


SCHEMA = {
    "type": "object",
    "properties": {
        "summary": {"type": "string", "description": "Two or three sentences for the owner: where things stand and the main decision needed."},
        "transcript": {"type": "array", "items": {
            "type": "object",
            "properties": {"speaker": {"type": "string", "enum": [a["id"] for a in AGENTS]}, "text": {"type": "string"}},
            "required": ["speaker", "text"], "additionalProperties": False}},
        "proposals": {"type": "array", "items": {
            "type": "object",
            "properties": {"owner": {"type": "string", "enum": [a["id"] for a in AGENTS]}, "title": {"type": "string"},
                           "why": {"type": "string"}, "change": {"type": "string"},
                           "impact": {"type": "string", "enum": ["high", "medium", "low"]},
                           "effort": {"type": "string", "enum": ["small", "medium", "large"]}},
            "required": ["owner", "title", "why", "change", "impact", "effort"], "additionalProperties": False}},
    },
    "required": ["summary", "transcript", "proposals"],
    "additionalProperties": False,
}


def _claude_meeting(kind: str, topic: str, m: dict, open_ideas: list[dict]) -> dict:
    import anthropic

    roster = "\n".join(f"- {a['id']} ({a['name']}, {a['role']}): {a['about']}" for a in AGENTS)
    system = (
        "You are running a meeting of the bots that make up Restaurant Scout, a one-person business that finds independent "
        "restaurants with weak websites, builds them a better site, emails them and books 15-minute Google Meet calls to sell it.\n\n"
        f"The team:\n{roster}\n\n"
        + memos.prompt_block() +
        "Write the meeting as a short, natural discussion (10 to 16 turns). The manager chairs: opens, keeps it on track, holds the others to a quality bar, and closes by summarizing for the boss (the owner). Each bot reports "
        "on its own numbers, says honestly what isn't working, and reacts to the others. They should disagree when the "
        "numbers support it. Ground every claim in the metrics JSON; never invent numbers, restaurants or results. Pay "
        "special attention to what the owner fixes by hand (layout overrides, pasted links, email edits): each is a sign a "
        "bot should do better. Then list 2 to 5 concrete improvement proposals, each owned by one bot, specific enough "
        "that a developer could implement it. Don't repeat ideas already on the board. Proposals must respect the project "
        "rules below; never propose scraping Instagram/Yelp/Tock, getting around bot walls, or sending email automatically.\n\n"
        "## Project rules (CLAUDE.md)\n" + (ROOT / "CLAUDE.md").read_text(encoding="utf-8")
        + "\n\n## Sales playbook\n" + (ROOT / "playbook.md").read_text(encoding="utf-8"))
    user = json.dumps({"meeting": kind, "topic": topic or "weekly review: how are we doing and what should we improve?",
                       "today": dt.date.today().isoformat(), "metrics": m,
                       "ideas_already_on_board": [{"title": i["title"], "status": i["status"]} for i in open_ideas]},
                      ensure_ascii=False, indent=1)
    resp = anthropic.Anthropic().beta.messages.create(
        model=MODEL, max_tokens=12000, betas=["server-side-fallback-2026-07-01"], fallbacks="default",
        system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
        output_config={"effort": "medium", "format": {"type": "json_schema", "schema": SCHEMA}},
        messages=[{"role": "user", "content": user}])
    if resp.stop_reason in ("refusal", "max_tokens"):
        raise RuntimeError(f"meeting stopped early ({resp.stop_reason})")
    return json.loads(next(b.text for b in resp.content if b.type == "text"))


def _rule_meeting(kind: str, topic: str, m: dict, open_ideas: list[dict]) -> dict:
    """The same meeting from the numbers alone, no AI."""
    T, P = [], []
    say = lambda who, text: T.append({"speaker": who, "text": text})
    idea = lambda who, title, why, change, impact="medium", effort="small": P.append(
        {"owner": who, "title": title, "why": why, "change": change, "impact": impact, "effort": effort})
    L, B, E, O, F = m["leads"], m["builds"], m["emails"], m["outcomes"], m["your_fixes"]
    Q = m.get("quality") or {"grades": {}, "issues": {}, "top_issues": []}
    say("manager", "Quick check-in, everyone. " + (f"Topic: {topic}. " if topic else "") + "Numbers first, then quality, then what we change.")
    latest = memos.all_memos()[:2]
    if latest:
        say("manager", "First, the boss's latest memo" + ("s" if len(latest) > 1 else "") + ": "
            + " Also: ".join(m["text"] for m in latest) + " Everyone works from that now.")
    say("scout", f"I've checked {L.get('total', 0)} restaurants over {m['scans']} scan{'s' if m['scans'] != 1 else ''}. {L.get('no_site', 0)} have no real site of their own "
                 f"and {L.get('strong', 0)} are strong leads. I skipped {m['franchises_skipped']} chains and franchises.")
    if B["count"]:
        weak = ", ".join(f"{t} ({n})" for t, n in B["checks_new_sites_still_miss"][:3])
        say("builder", f"{B['count']} sites built, averaging {B['avg_after']}/100" + (f", up from {B['avg_before']} on the old sites" if B["avg_before"] else "")
            + "." + (f" Where my sites still fall short: {weak}." if weak else ""))
    else:
        say("builder", "No sites built yet. I'm ready as soon as leads are picked.")
    built_no_email = B["count"] - E["count"]
    say("writer", f"{E['count']} emails written ({', '.join(f'{v} by {k}' for k, v in E['written_by'].items()) or 'none yet'}). "
        + (f"You edited {E['you_edited']} of them, changing about {E['avg_share_changed']}% of the text on average. " if E["you_edited"] else "")
        + (f"{built_no_email} built sites still need an email." if built_no_email > 0 else ""))
    replies = O.get("replied", 0) + O.get("meeting", 0) + O.get("won", 0) + O.get("not_interested", 0)
    sent = E["status"].get("sent", 0) + replies
    say("planner", f"{sent} emails sent, {replies} replies, {O.get('meeting', 0)} meetings booked, {O.get('won', 0)} won."
        + (" Too early to judge reply rates." if sent < 10 else f" That's a {round(100 * replies / sent)}% reply rate."))
    # The manager's quality review
    grades = ", ".join(f"{BY_ID[a]['name']} {g}" for a, g in Q["grades"].items() if g != "–")
    hi = Q["issues"].get("high", 0)
    say("manager", (f"Quality grades this week: {grades}. " if grades else "")
        + (f"{hi} serious issue{'s' if hi != 1 else ''} to fix before anything goes out" + (f", starting with: {Q['top_issues'][0]['title']}." if Q["top_issues"] else ".")
           if hi else "No serious quality issues. Good work."))
    seen = {}
    for f in (f for f in Q["top_issues"] if f["severity"] == "high"):
        seen.setdefault((f["agent"], f["detail"]), []).append(f["title"].split(":")[0])
    for (who, detail), names in list(seen.items())[:2]:
        say(who, f"That's on me: {', '.join(names[:3])}{' and others' if len(names) > 3 else ''}. {detail} I'll take care of it.")
    # Proposals from the patterns
    if B["owner_info_still_needed"]:
        top, n = B["owner_info_still_needed"][0]
        if n >= 2:
            say("builder", f"The thing I most often can't find is '{top}': {n} sites. That slows every pitch down.")
            idea("builder", f"Find '{top.lower()}' automatically more often",
                 f"{n} of {B['count']} built sites still need it from the owner.",
                 f"Look harder for it during research (contact pages, footer links, link-in-bio pages) before adding it to the to-do list.")
    if E["no_address_found"]:
        say("writer", f"{E['no_address_found']} of my drafts have no email address to send to.")
        idea("writer", "Find a contact route for every draft",
             f"{E['no_address_found']} drafts have no email address.",
             "When no email is found, show the contact form, Instagram or phone as the way to reach them, and check the site's contact page.",
             "high")
    if E["you_edited"] >= 2 and (E["avg_share_changed"] or 0) >= 15:
        idea("writer", "Learn from the owner's email edits", f"The owner rewrites about {E['avg_share_changed']}% of each email.",
             "Compare first drafts with the sent versions and update playbook.md with the patterns (tone, length, openers).", "high")
    if F["layout_overrides"]:
        lay, n = max(F["layout_overrides"].items(), key=lambda x: x[1])
        say("builder", f"You switched layouts by hand {sum(F['layout_overrides'].values())} times, mostly to {lay}. I should be picking that myself.")
        idea("builder", f"Pick the {lay} layout in the cases where it's being chosen by hand",
             f"{n} manual switches to {lay}.", "Review those restaurants' types and update choose_layout's rules to match.")
    if F["links_pasted"]:
        idea("builder", "Find the links the owner keeps pasting", f"{F['links_pasted']} links were pasted by hand.",
             "Check which kinds of link they are (booking, menu, link-in-bio) and add those sources to research.py.")
    for title, n in B["checks_new_sites_still_miss"][:1]:
        if n >= max(2, B["count"] // 2):
            idea("builder", f"Fix '{title}' on new sites", f"{n} of {B['count']} new sites still miss it.",
                 f"Change the templates or research so new sites pass the '{title}' check.", "high")
    if built_no_email > 0:
        idea("planner", "Draft emails for every built site", f"{built_no_email} built sites have no email yet.",
             "Add a 'Draft all' button to the Plan tab.", "medium")
    if "Claude" not in E["written_by"] and E["count"]:
        idea("manager", "Turn on Claude for emails and meetings", "Every email so far came from the template.",
             "Add an Anthropic key in Settings so emails and meetings use the restaurant's details more deeply.", "high")
    if L.get("strong", 0) > B["count"] * 2:
        say("planner", f"We have {L.get('strong', 0)} strong leads and only {B['count']} sites built. Building is the bottleneck.")
    taken = {i["title"].lower() for i in open_ideas}
    P = [p for p in P if p["title"].lower() not in taken][:5]
    say("manager", f"Good. {len(P)} idea{'s' if len(P) != 1 else ''} going on the board for approval." if P else "Nothing new to propose. Let's keep going.")
    summary = (f"{L.get('strong', 0)} strong leads, {B['count']} sites built, {E['count']} emails written, {replies} replies. "
               + (f"{len(P)} improvement ideas are waiting for your OK." if P else "No new ideas this time."))
    return {"summary": summary, "transcript": T, "proposals": P}


def hold(kind: str = "weekly", topic: str = "", use_claude: bool = True) -> dict:
    m = metrics.gather()
    q = quality.run()
    m["quality"] = {"grades": q["grades"], "issues": q["summary"],
                    "top_issues": [{k: f[k] for k in ("severity", "agent", "title", "detail")} for f in q["flags"][:8]]}
    open_ideas = [i for i in ideas() if i["status"] in ("proposed", "approved")]
    how, note = "rules", ""
    data = None
    if use_claude and (os.environ.get("ANTHROPIC_API_KEY") or (Path.home() / ".config" / "anthropic").exists()):
        try:
            data, how = _claude_meeting(kind, topic, m, open_ideas), "Claude"
        except Exception as e:
            note = f"Claude couldn't run the meeting ({type(e).__name__}); this is the rule-based version."
    if data is None:
        data = _rule_meeting(kind, topic, m, open_ideas)
    now = dt.datetime.now()
    mid = f"{now:%Y%m%d-%H%M%S}"
    label = {"weekly": "Weekly review", "standup": "Stand-up", "topic": "Discussion"}.get(kind, kind.title())
    new_ideas = [{"id": uuid.uuid4().hex[:10], "status": "proposed", "meeting": label, "meeting_id": mid,
                  "proposed": now.isoformat(timespec="seconds"), **p} for p in data["proposals"]]
    rec = {"id": mid, "kind": kind, "label": label, "topic": topic, "held": now.isoformat(timespec="seconds"), "how": how,
           "note": note, "summary": data["summary"], "transcript": data["transcript"], "ideas": [i["id"] for i in new_ideas],
           "metrics": m}
    MEET_DIR.mkdir(parents=True, exist_ok=True)
    (MEET_DIR / f"{mid}.json").write_text(json.dumps(rec, indent=1, ensure_ascii=False), encoding="utf-8")
    with _lock:
        _save_ideas(ideas() + new_ideas)
    activity.log("manager", f"Held a {label.lower()}: {len(new_ideas)} new idea{'s' if len(new_ideas) != 1 else ''} for you", "meeting",
                 meeting=mid)
    return {**rec, "new_ideas": new_ideas}


# ---------------------------------------------------------------- the boss speaks up in a meeting
REPLY_SCHEMA = {
    "type": "object",
    "properties": {
        "turns": {"type": "array", "description": "2 to 6 turns answering the boss, the manager last.", "items": {
            "type": "object",
            "properties": {"speaker": {"type": "string", "enum": [a["id"] for a in AGENTS]}, "text": {"type": "string"}},
            "required": ["speaker", "text"], "additionalProperties": False}},
        "proposals": SCHEMA["properties"]["proposals"],
        "memo": {"type": "string", "description": "If the boss gave a standing instruction or decision the whole team must "
                                                  "follow from now on, that instruction in one sentence. Otherwise empty."},
    },
    "required": ["turns", "proposals", "memo"],
    "additionalProperties": False,
}
TOPIC_OWNER = [("scout", r"scan|lead|chain|franchise|area|radius|restaurants? (found|near)"),
               ("builder", r"site|build|design|layout|color|logo|photo|menu|template"),
               ("writer", r"email|draft|subject|tone|wording|pitch|writ"),
               ("planner", r"meet|call|calendar|schedul|follow.?up|repl|book|pipeline|today")]


def _owner_of(text: str) -> str:
    import re
    return next((a for a, rx in TOPIC_OWNER if re.search(rx, text, re.I)), "manager")


def _claude_reply(rec: dict, text: str, m: dict) -> dict:
    import anthropic
    roster = "\n".join(f"- {a['id']} ({a['name']}, {a['role']}): {a['about']}" for a in AGENTS)
    system = (
        "You are the bots of Restaurant Scout in the middle of a team meeting. The boss (the owner) just spoke up with a "
        "question or a change they want. Answer the way the team would: the bot whose job it is answers first, others add "
        "only if they have something real, and the manager closes by confirming what happens next. Short turns, plain "
        "talk, honest about limits. Ground every number in the metrics JSON; never invent results. If the boss asks for a "
        "change, turn it into a concrete proposal owned by the right bot (it goes on the ideas board already approved), "
        "and if it's a standing rule for the team, write it as the memo. Never agree to break the project rules (no "
        "scraping Instagram/Yelp/Tock, no getting around bot walls, never sending email automatically): say so and offer "
        "the closest allowed option.\n\n"
        f"The team:\n{roster}\n\n" + memos.prompt_block()
        + "## Project rules (CLAUDE.md)\n" + (ROOT / "CLAUDE.md").read_text(encoding="utf-8")
        + "\n\n## Sales playbook\n" + (ROOT / "playbook.md").read_text(encoding="utf-8"))
    user = json.dumps({"meeting": rec["label"], "summary_so_far": rec["summary"],
                       "transcript_so_far": rec["transcript"][-40:], "boss_says": text, "metrics": m,
                       "ideas_on_board": [{"title": i["title"], "status": i["status"]} for i in ideas()[-20:]]},
                      ensure_ascii=False, indent=1)
    resp = anthropic.Anthropic().beta.messages.create(
        model=MODEL, max_tokens=6000, betas=["server-side-fallback-2026-07-01"], fallbacks="default",
        system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
        output_config={"effort": "medium", "format": {"type": "json_schema", "schema": REPLY_SCHEMA}},
        messages=[{"role": "user", "content": user}])
    if resp.stop_reason in ("refusal", "max_tokens"):
        raise RuntimeError(resp.stop_reason)
    return json.loads(next(b.text for b in resp.content if b.type == "text"))


def _rule_reply(text: str) -> dict:
    owner = _owner_of(text)
    name = BY_ID[owner]["name"]
    if "?" in text:
        from .chat import _offline_reply
        ans = _offline_reply(owner).split("\n\n(Add an Anthropic key")[0]
        return {"turns": [{"speaker": owner, "text": ans},
                          {"speaker": "manager", "text": "Does that answer it, boss? Add an Anthropic key and we can really talk it through."}],
                "proposals": [], "memo": ""}
    return {"turns": [{"speaker": "manager", "text": f"Got it. That's {name}'s area: I've put it on the ideas board as approved "
                                                     "and sent it to the whole team as a memo."}],
            "proposals": [{"owner": owner, "title": text[:90], "why": "Asked for by the boss in a meeting.", "change": text,
                           "impact": "medium", "effort": "medium"}],
            "memo": text}


def respond(meeting_id: str, text: str) -> dict:
    """The boss speaks up during a meeting. Returns the new turns and any ideas or memo it produced."""
    f = MEET_DIR / f"{meeting_id}.json"
    if not meeting_id.replace("-", "").isdigit() or not f.exists():
        raise KeyError(meeting_id)
    text = " ".join(text.split())[:2000]
    rec = json.loads(f.read_text())
    m = rec.get("metrics") or metrics.gather()
    data = None
    if os.environ.get("ANTHROPIC_API_KEY") or (Path.home() / ".config" / "anthropic").exists():
        try:
            data = _claude_reply(rec, text, m)
        except Exception:
            data = None
    data = data or _rule_reply(text)
    now = dt.datetime.now()
    new_ideas = [{"id": uuid.uuid4().hex[:10], "status": "approved", "from_boss": True, "meeting": rec["label"],
                  "meeting_id": meeting_id, "proposed": now.isoformat(timespec="seconds"),
                  "decided": now.isoformat(timespec="seconds"), **p} for p in data["proposals"]]
    turns = [{"speaker": "boss", "text": text}] + data["turns"]
    rec["transcript"] += turns
    rec["ideas"] = rec.get("ideas", []) + [i["id"] for i in new_ideas]
    f.write_text(json.dumps(rec, indent=1, ensure_ascii=False), encoding="utf-8")
    if new_ideas:
        with _lock:
            _save_ideas(ideas() + new_ideas)
    memo = memos.add(data["memo"]) if data.get("memo") else None
    activity.log("manager", f"You spoke up in the {rec['label'].lower()}: \"{text[:80]}\"", "meeting", meeting=meeting_id)
    return {"turns": turns, "new_ideas": new_ideas, "memo": memo}
