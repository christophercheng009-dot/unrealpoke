"""Shared activity feed: one line of JSON per event in reports/team/activity.jsonl."""
from __future__ import annotations

import datetime as dt
import json
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TEAM_DIR = ROOT / "reports" / "team"
FEED = TEAM_DIR / "activity.jsonl"
_lock = threading.Lock()


def log(agent: str, text: str, kind: str = "info", **extra) -> None:
    """Never raises: the feed is nice to have, not worth breaking a scan or build over."""
    try:
        TEAM_DIR.mkdir(parents=True, exist_ok=True)
        rec = {"at": dt.datetime.now().isoformat(timespec="seconds"), "agent": agent, "text": text, "kind": kind, **extra}
        with _lock, FEED.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except OSError:
        pass


def recent(n: int = 60) -> list[dict]:
    if not FEED.exists():
        return []
    lines = FEED.read_text(encoding="utf-8").splitlines()[-n:]
    out = []
    for ln in reversed(lines):
        try:
            out.append(json.loads(ln))
        except json.JSONDecodeError:
            continue
    return out
