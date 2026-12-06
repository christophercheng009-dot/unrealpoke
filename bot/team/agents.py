"""Who's on the team, and what each one is doing right now (from the app's real state)."""
from __future__ import annotations

AGENTS = [
    {"id": "manager", "name": "Manager", "role": "Operations manager", "color": "#a78bfa", "icon": "◆", "building": "City Hall",
     "about": "Oversees the team and reports to you: checks the quality of every lead, site and email, chairs meetings, "
              "and turns plans into actions for your approval."},
    {"id": "scout", "name": "Scout", "role": "Scanner", "color": "#38bdf8", "icon": "◎", "building": "Radar Tower",
     "about": "Finds independent restaurants in an area and grades their web presence on 23 points."},
    {"id": "builder", "name": "Builder", "role": "Site builder", "color": "#f59e0b", "icon": "▲", "building": "Design Studio",
     "about": "Builds each restaurant a site in its own colors, layout and voice, then grades it."},
    {"id": "writer", "name": "Writer", "role": "Email drafter", "color": "#34d399", "icon": "✎", "building": "Post Office",
     "about": "Writes a tailored outreach email per site, following the playbook."},
    {"id": "planner", "name": "Planner", "role": "Planner & scheduler", "color": "#f472b6", "icon": "◷", "building": "Clock Tower",
     "about": "Plans each day and schedules every sales call: 15-minute Google Meets (or a phone call), calendar invites "
              "with your Meet link, prep notes and follow-ups."},
]
BY_ID = {a["id"]: a for a in AGENTS}


def status(live: dict, plan: dict, metrics: dict) -> list[dict]:
    """live: {"scan": {running, label, done, total}, "build": {current, pending}, "chat_busy", "meeting_busy"}."""
    out = []
    sc, bd = live.get("scan") or {}, live.get("build") or {}
    tasks = plan.get("tasks", [])
    for a in AGENTS:
        s = {"state": "idle", "doing": ""}
        if a["id"] == "scout":
            if sc.get("running"):
                s = {"state": "working", "doing": f"Scanning {sc.get('label') or 'an area'}"
                     + (f": {sc['done']}/{sc['total']} checked" if sc.get("total") else "")}
            else:
                s["doing"] = f"{metrics['leads']['total']} restaurants checked across {metrics['scans']} scan{'s' if metrics['scans'] != 1 else ''}"
        elif a["id"] == "builder":
            if bd.get("current"):
                s = {"state": "working", "doing": f"Building {bd['current']}" + (f" (+{len(bd['pending'])} queued)" if bd.get("pending") else "")}
            else:
                n = sum(1 for t in tasks if t["kind"] == "build")
                s = {"state": "waiting" if n else "idle",
                     "doing": f"{metrics['builds']['count']} sites built" + (f" · {n} strong leads ready" if n else "")}
        elif a["id"] == "writer":
            n = sum(1 for t in tasks if t["kind"] in ("draft", "follow_up"))
            s = {"state": "waiting" if n else "idle",
                 "doing": f"{metrics['emails']['count']} emails written" + (f" · {n} to write" if n else "")}
        elif a["id"] == "planner":
            urgent = [t for t in tasks if t["kind"] in ("prep", "reply", "outcome")]
            s = {"state": "waiting" if urgent else "idle",
                 "doing": urgent[0]["title"] if urgent else f"{len(tasks)} things on today's list"}
        elif a["id"] == "manager":
            if live.get("meeting_busy"):
                s = {"state": "working", "doing": "Running a team meeting"}
            elif live.get("chat_busy"):
                s = {"state": "working", "doing": "Thinking about your message"}
            else:
                p, q = metrics.get("proposals_open", 0), metrics.get("quality_flags", 0)
                s = {"state": "waiting" if (p or q) else "idle",
                     "doing": " · ".join(x for x in (f"{q} quality issues flagged" if q else "",
                                                       f"{p} ideas waiting for your OK" if p else "")) or "All quality checks pass"}
        out.append({**a, **s})
    return out
