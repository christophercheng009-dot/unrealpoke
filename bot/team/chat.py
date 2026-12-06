"""Talk to any bot in the city. Each one answers in its own role with live data; the Manager sees everything.

Bots can look things up (leads, sites, emails, today's plan, quality flags) but never act on their own:
anything that costs money or leaves your computer comes back as an action card you approve (scan, build,
draft an email, book a meeting, hold a meeting).

With an Anthropic key, Claude plays each bot. Without one, each bot gives a status report from the data."""
from __future__ import annotations

import datetime as dt
import json
import os
import threading
import uuid
from pathlib import Path

from builder.build import lead_key, list_builds
from scanner.chains import drop_franchises

from . import activity, memos, metrics, quality
from .agents import AGENTS, BY_ID

ROOT = Path(__file__).resolve().parent.parent
REPORTS = ROOT / "reports"
CHAT_DIR = REPORTS / "team" / "chats"
MODEL = "claude-opus-5-5"
_convos: dict[str, list] = {}     # agent id -> API message history (this session)
_lock = threading.Lock()
BUSY = set()

FOCUS = {
    "manager": "You oversee the whole operation and report to the boss. You hold every bot to a quality bar, give honest "
               "assessments, and recommend what the boss should approve next. You can propose any action.",
    "scout": "You run scans: finding independent restaurants (never chains or franchises), checking whether they have a real "
             "site of their own, and grading their web presence. You can propose scans.",
    "builder": "You build restaurant sites: matching their colors, logo and photos, picking a layout per kind of place, keeping "
               "a real site's palette on reworks. You can propose builds.",
    "writer": "You write outreach emails tailored to each restaurant following the playbook. You can propose drafting emails.",
    "planner": "You plan the boss's day and schedule every sales call: 15-minute Google Meets (or a phone call if the owner "
               "prefers), with a calendar invite carrying the boss's Meet link and prep notes. You track the pipeline and "
               "follow-ups, and you can propose booking meetings.",
}


# ---------------------------------------------------------------- data the bots can look up
def _scans() -> list[Path]:
    return sorted((d for d in REPORTS.iterdir() if (d / "leads.json").exists()), key=lambda d: d.stat().st_mtime,
                  reverse=True) if REPORTS.exists() else []


def list_scans() -> list[dict]:
    out = []
    for d in _scans()[:15]:
        meta = json.loads((d / "leads.json").read_text()).get("meta", {})
        out.append({"scan_id": d.name, "area": meta.get("location", d.name), "radius_mi": meta.get("radius_mi"),
                    "when": meta.get("finished") or meta.get("started")})
    return out


def list_leads(scan_id: str = "", which: str = "strong", limit: int = 10) -> dict:
    dirs = [REPORTS / scan_id] if scan_id else _scans()[:1]
    if not dirs or not (dirs[0] / "leads.json").exists():
        return {"error": "no such scan"}
    d = dirs[0]
    data = drop_franchises(json.loads((d / "leads.json").read_text()))
    builds = list_builds(d.name)
    rows = []
    for a in data["results"]:
        k = lead_key(a)
        st, b = a.get("site_status"), builds.get(k)
        if which == "no_site" and st not in ("no_site", "social_only", "ordering_only", "directory_site", "down", "parked"):
            continue
        if which == "needs_work" and not (st == "has_site" and a.get("site_score", 100) < 70):
            continue
        if which == "built" and not b:
            continue
        if which == "strong" and a.get("opportunity", 0) < 60:
            continue
        rows.append({"name": a["restaurant"]["name"], "key": k, "status": st, "site_score": a.get("site_score"),
                     "opportunity": a.get("opportunity"), "top_issue": (a.get("missing") or [""])[0][:160],
                     "built": bool(b), "new_score": b["new"]["score"] if b else None,
                     "email": (b.get("email") or {}).get("status") if b else None})
    rows.sort(key=lambda r: -(r["opportunity"] or 0))
    return {"scan_id": d.name, "count": len(rows), "leads": rows[:max(1, min(int(limit), 30))]}


def explain_restaurant(name: str) -> dict:
    n = name.lower().strip()
    for d in _scans():
        raw = json.loads((d / "leads.json").read_text())
        for c in (raw.get("meta") or {}).get("chains_detail") or []:
            if n in c["name"].lower():
                return {"name": c["name"], "scan_id": d.name, "skipped_as_chain": True, "why": c.get("why", "")}
        kept = drop_franchises(raw)
        kept_keys = {lead_key(a) for a in kept["results"]}
        builds = list_builds(d.name)
        for a in raw["results"]:
            if n in a["restaurant"]["name"].lower():
                k = lead_key(a)
                b = builds.get(k)
                out = {"name": a["restaurant"]["name"], "scan_id": d.name, "key": k, "address": a["restaurant"].get("address"),
                       "skipped_as_chain": k not in kept_keys, "site_status": a.get("site_status"), "site_url": a.get("site_url"),
                       "site_score": a.get("site_score"), "opportunity": a.get("opportunity"),
                       "problems": (a.get("missing") or [])[:8], "own_site_search": a.get("own_site_search") or {}}
                if b:
                    out["build"] = {"slug": b["slug"], "new_score": b["new"]["score"], "layout": b.get("layout"),
                                    "changes": [c["change"] for c in b.get("changes", [])][:6], "todo": b.get("todo", [])[:5]}
                    e = b.get("email")
                    if e:
                        out["email"] = {"status": e.get("status"), "subject": e.get("subject"), "body": e.get("body", "")[:1500],
                                        "meeting": e.get("meeting")}
                return out
    return {"error": f"No restaurant matching '{name}' in any scan"}


def todays_plan() -> dict:
    from planner.plan import plan
    p = plan()
    return {"pipeline": p["pipeline"], "tasks": [{k: t[k] for k in ("kind", "title", "why", "scan")} for t in p["tasks"][:15]],
            "meetings": [{k: m.get(k) for k in ("name", "when", "minutes", "notes", "outcome")} for m in p["meetings"]]}


def quality_report(agent: str = "") -> dict:
    q = quality.run()
    flags = [f for f in q["flags"] if not agent or f["agent"] == agent]
    return {"grades": q["grades"], "issues": q["summary"], "flags": [{k: f.get(k) for k in ("severity", "agent", "title", "detail")} for f in flags[:20]]}


TOOLS = [
    {"name": "list_scans", "description": "List saved scans (areas searched), newest first.",
     "input_schema": {"type": "object", "properties": {}, "additionalProperties": False}},
    {"name": "list_leads", "description": "Leads from a scan (newest scan if scan_id is empty), best opportunities first.",
     "input_schema": {"type": "object", "properties": {
         "scan_id": {"type": "string"}, "which": {"type": "string", "enum": ["strong", "no_site", "needs_work", "built", "all"]},
         "limit": {"type": "integer"}}, "required": ["which"], "additionalProperties": False}},
    {"name": "explain_restaurant", "description": "Everything known about one restaurant by name: scan result, problems, why it was skipped, its built site and email.",
     "input_schema": {"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"], "additionalProperties": False}},
    {"name": "todays_plan", "description": "Today's to-do list, pipeline counts and meetings.",
     "input_schema": {"type": "object", "properties": {}, "additionalProperties": False}},
    {"name": "quality_report", "description": "The Manager's quality flags and grades. agent filters to one bot (scout, builder, writer, planner).",
     "input_schema": {"type": "object", "properties": {"agent": {"type": "string"}}, "additionalProperties": False}},
    {"name": "team_metrics", "description": "Team numbers: leads, build scores, email edits by the boss, replies, wins.",
     "input_schema": {"type": "object", "properties": {}, "additionalProperties": False}},
    {"name": "propose_action", "description": (
        "Propose an action for the boss to approve with one tap. Nothing happens until they approve. kinds: "
        "scan (needs location, radius_mi), build (needs scan_id and restaurant names), draft_email (scan_id, names; sites must be built), "
        "book_meeting (scan_id, one name, when as YYYY-MM-DDTHH:MM, minutes), meeting (a team meeting; topic)."),
     "input_schema": {"type": "object", "properties": {
         "kind": {"type": "string", "enum": ["scan", "build", "draft_email", "book_meeting", "meeting"]},
         "summary": {"type": "string", "description": "One line the boss sees on the card."},
         "location": {"type": "string"}, "radius_mi": {"type": "number"}, "scan_id": {"type": "string"},
         "names": {"type": "array", "items": {"type": "string"}}, "when": {"type": "string"}, "minutes": {"type": "integer"},
         "topic": {"type": "string"}}, "required": ["kind", "summary"], "additionalProperties": False}},
]
ALLOWED_ACTIONS = {"manager": {"scan", "build", "draft_email", "book_meeting", "meeting"}, "scout": {"scan"},
                   "builder": {"build"}, "writer": {"draft_email"}, "planner": {"book_meeting", "meeting"}}


def _resolve(scan_id: str, names: list[str]) -> list[dict]:
    """Turn restaurant names into {name, key, slug} in a scan."""
    d = REPORTS / scan_id if scan_id else (_scans()[:1] or [None])[0]
    if not d or not (d / "leads.json").exists():
        return []
    data = drop_franchises(json.loads((d / "leads.json").read_text()))
    builds = list_builds(d.name)
    out = []
    for n in names or []:
        for a in data["results"]:
            if n.lower().strip() in a["restaurant"]["name"].lower():
                k = lead_key(a)
                out.append({"name": a["restaurant"]["name"], "key": k, "slug": (builds.get(k) or {}).get("slug", ""),
                            "scan_id": d.name})
                break
    return out


def make_action(agent: str, inp: dict) -> dict:
    kind = inp["kind"]
    if kind not in ALLOWED_ACTIONS.get(agent, set()):
        return {"error": f"{BY_ID[agent]['name']} can't propose '{kind}'. Ask the Manager or the right bot."}
    card = {"id": uuid.uuid4().hex[:8], "type": "action", "kind": kind, "summary": inp.get("summary", ""), "agent": agent}
    if kind == "scan":
        if not inp.get("location"):
            return {"error": "a scan needs a location"}
        card.update(location=inp["location"], radius_mi=max(.25, min(float(inp.get("radius_mi") or 1), 5)))
    elif kind in ("build", "draft_email", "book_meeting"):
        items = _resolve(inp.get("scan_id", ""), inp.get("names") or [])
        if kind != "build":
            items = [i for i in items if i["slug"]]
        if not items:
            return {"error": "couldn't match those restaurants" + (" to built sites" if kind != "build" else "")}
        card.update(items=items[:10], scan_id=items[0]["scan_id"])
        if kind == "book_meeting":
            try:
                dt.datetime.fromisoformat(inp.get("when", ""))
            except ValueError:
                return {"error": "when must be YYYY-MM-DDTHH:MM"}
            card.update(when=inp["when"], minutes=int(inp.get("minutes") or 20), items=items[:1])
    elif kind == "meeting":
        card.update(topic=inp.get("topic", ""))
    return card


def run_tool(agent: str, name: str, inp: dict, cards: list) -> dict:
    if name == "list_scans":
        return {"scans": list_scans()}
    if name == "list_leads":
        return list_leads(inp.get("scan_id", ""), inp.get("which", "strong"), inp.get("limit") or 10)
    if name == "explain_restaurant":
        return explain_restaurant(inp.get("name", ""))
    if name == "todays_plan":
        return todays_plan()
    if name == "quality_report":
        return quality_report(inp.get("agent", ""))
    if name == "team_metrics":
        return metrics.gather()
    if name == "propose_action":
        card = make_action(agent, inp)
        if "error" not in card:
            cards.append(card)
            return {"ok": True, "note": "Card shown to the boss with an Approve button. Don't claim it has run."}
        return card
    return {"error": f"unknown tool {name}"}


# ---------------------------------------------------------------- history shown in the UI
def history(agent: str) -> list[dict]:
    f = CHAT_DIR / f"{agent}.json"
    try:
        return json.loads(f.read_text()) if f.exists() else []
    except json.JSONDecodeError:
        return []


def _append(agent: str, rec: dict) -> None:
    CHAT_DIR.mkdir(parents=True, exist_ok=True)
    h = history(agent)[-80:] + [rec]
    (CHAT_DIR / f"{agent}.json").write_text(json.dumps(h, indent=1, ensure_ascii=False), encoding="utf-8")


def clear(agent: str) -> None:
    _convos.pop(agent, None)
    f = CHAT_DIR / f"{agent}.json"
    if f.exists():
        f.unlink()


# ---------------------------------------------------------------- answering
def _offline_reply(agent: str) -> str:
    q = quality.run()
    p = todays_plan()
    m = metrics.gather()
    mine = [f for f in q["flags"] if agent == "manager" or f["agent"] == agent]
    tasks = {"scout": ["build"], "builder": ["build"], "writer": ["draft", "send", "follow_up"],
             "planner": ["prep", "reply", "outcome", "follow_up"], "manager": None}[agent]
    todo = [t for t in p["tasks"] if tasks is None or t["kind"] in tasks][:4]
    lines = {
        "manager": f"Here's where we stand, boss: {m['leads'].get('strong', 0)} strong leads, {m['builds']['count']} sites built, "
                   f"{m['emails']['count']} emails written. Quality grades: "
                   + ", ".join(f"{BY_ID[a]['name']} {g}" for a, g in q["grades"].items() if g != "–") + ".",
        "scout": f"I've checked {m['leads'].get('total', 0)} restaurants in {m['scans']} scans; {m['leads'].get('no_site', 0)} have no real site.",
        "builder": f"{m['builds']['count']} sites built, averaging {m['builds']['avg_after'] or '–'}/100.",
        "writer": f"{m['emails']['count']} emails written; you edited {m['emails']['you_edited']}.",
        "planner": "Pipeline: " + ", ".join(f"{s['label']} {s['count']}" for s in p["pipeline"] if s["count"]) + ".",
    }[agent]
    if mine:
        lines += "\n\nQuality issues on my desk:\n" + "\n".join(f"- {f['title']}: {f['detail']}" for f in mine[:4])
    if todo:
        lines += "\n\nNext up:\n" + "\n".join(f"- {t['title']}" for t in todo)
    return lines + "\n\n(Add an Anthropic key in Settings and I can really talk things through with you.)"


def ask(agent: str, text: str) -> dict:
    if agent not in BY_ID:
        raise KeyError(agent)
    now = dt.datetime.now().isoformat(timespec="seconds")
    _append(agent, {"role": "boss", "text": text, "at": now})
    cards: list = []
    if not (os.environ.get("ANTHROPIC_API_KEY") or (Path.home() / ".config" / "anthropic").exists()):
        reply = _offline_reply(agent)
        rec = {"role": "bot", "text": reply, "cards": [], "at": now, "how": "status report"}
        _append(agent, rec)
        return rec
    import anthropic

    a = BY_ID[agent]
    roster = "\n".join(f"- {x['name']} ({x['role']}, in the {x['building']}): {x['about']}" for x in AGENTS)
    system = (
        f"You are {a['name']}, the {a['role']} bot in Restaurant Scout, shown as the {a['building']} in a little city of bots. "
        f"{FOCUS[agent]}\nThe person talking to you is the boss: the owner of this one-person business that finds independent "
        f"restaurants with weak web presence, builds them better sites, emails them and sells the site on a 15-minute Google Meet or phone call.\n\n"
        f"The team:\n{roster}\n\n"
        + memos.prompt_block(agent) +
        "Talk like a sharp, friendly colleague: short, concrete, honest about problems. Use the tools for facts; never invent "
        "numbers, restaurants or results. To do anything (scan, build, draft, book, hold a meeting) use propose_action: the boss "
        "approves it on a card, and you must not claim it already happened. Outside your own job, point the boss to the right "
        "bot. Plain text, no markdown headings; short lists are fine.\n\n"
        "## Project rules\n" + (ROOT / "CLAUDE.md").read_text(encoding="utf-8")
        + "\n\n## Sales playbook\n" + (ROOT / "playbook.md").read_text(encoding="utf-8"))
    client = anthropic.Anthropic()
    with _lock:
        msgs = _convos.setdefault(agent, [])
        msgs.append({"role": "user", "content": f"[{dt.datetime.now():%A %Y-%m-%d %H:%M}] {text}"})
        BUSY.add(agent)
        reply = ""
        try:
            for _ in range(8):
                resp = client.beta.messages.create(
                    model=MODEL, max_tokens=8000, betas=["server-side-fallback-2026-07-01"], fallbacks="default",
                    system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
                    tools=TOOLS, output_config={"effort": "medium"}, messages=msgs)
                msgs.append({"role": "assistant", "content": resp.content})
                if resp.stop_reason == "refusal":
                    reply = "I can't help with that one."
                    break
                uses = [b for b in resp.content if b.type == "tool_use"]
                if resp.stop_reason != "tool_use" or not uses:
                    reply = "\n".join(b.text for b in resp.content if b.type == "text").strip()
                    break
                results = []
                for u in uses:
                    try:
                        out = run_tool(agent, u.name, dict(u.input), cards)
                        results.append({"type": "tool_result", "tool_use_id": u.id, "content": json.dumps(out, default=str)[:30000]})
                    except Exception as e:
                        results.append({"type": "tool_result", "tool_use_id": u.id, "is_error": True, "content": f"{type(e).__name__}: {e}"})
                msgs.append({"role": "user", "content": results})
            else:
                reply = reply or "That took too many steps; can you narrow it down?"
        except Exception as e:
            _convos[agent] = []          # start the API conversation fresh; the visible history is kept
            reply = f"I couldn't reach Claude ({type(e).__name__}: {str(e)[:140]}).\n\n" + _offline_reply(agent)
        finally:
            BUSY.discard(agent)
            if len(msgs) > 60:      # keep the conversation from growing forever: restart from a clean user turn
                cut = next((i for i in range(len(msgs) - 30, len(msgs)) if msgs[i]["role"] == "user" and isinstance(msgs[i]["content"], str)), None)
                if cut:
                    del msgs[:cut]
    rec = {"role": "bot", "text": reply, "cards": cards, "at": dt.datetime.now().isoformat(timespec="seconds"), "how": "Claude"}
    _append(agent, rec)
    if cards:
        activity.log(agent, f"Proposed {len(cards)} action{'s' if len(cards) > 1 else ''} for your approval", "proposal")
    return rec
