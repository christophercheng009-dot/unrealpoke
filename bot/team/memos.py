"""Memos from the boss: decisions and changes every bot must know about (e.g. "sales calls are now Google Meet").

Posted from Your HQ in the city. Saved in reports/team/memos.json, shown in the live feed, and put in front of every
bot in chats and meetings, so the whole team works from the latest decisions."""
from __future__ import annotations

import datetime as dt
import json
import threading
import uuid
from pathlib import Path

from . import activity

ROOT = Path(__file__).resolve().parent.parent
FILE = ROOT / "reports" / "team" / "memos.json"
_lock = threading.Lock()


def all_memos() -> list[dict]:
    try:
        return json.loads(FILE.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return []


def add(text: str, for_agents: list[str] | None = None) -> dict:
    text = " ".join(text.split())[:1500]
    if not text:
        raise ValueError("Write the memo first")
    m = {"id": uuid.uuid4().hex[:8], "text": text, "for": for_agents or ["all"],
         "at": dt.datetime.now().isoformat(timespec="seconds")}
    with _lock:
        ms = all_memos()
        ms.insert(0, m)
        FILE.parent.mkdir(parents=True, exist_ok=True)
        FILE.write_text(json.dumps(ms[:200], indent=1, ensure_ascii=False), encoding="utf-8")
    activity.log("manager", f"Memo from the boss to the team: {text[:160]}", "memo")
    return m


def remove(memo_id: str) -> None:
    with _lock:
        ms = [m for m in all_memos() if m["id"] != memo_id]
        FILE.write_text(json.dumps(ms, indent=1, ensure_ascii=False), encoding="utf-8")


def prompt_block(agent: str | None = None, n: int = 15) -> str:
    """The latest memos as text for a bot's instructions (newest first). Empty if there are none."""
    ms = [m for m in all_memos() if agent is None or "all" in m["for"] or agent in m["for"]][:n]
    if not ms:
        return ""
    return ("## Memos from the boss (newest first; these override anything older)\n"
            + "\n".join(f"- {m['at'][:10]}: {m['text']}" for m in ms) + "\n\n")
