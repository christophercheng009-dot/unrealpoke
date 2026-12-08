#!/usr/bin/env python3
"""Restaurant Scout: the desktop app.

Runs a small private web server on this computer (127.0.0.1 only) and opens the app
in its own window. Nothing is reachable from other computers.

    python app.py            # opens the app
    python app.py --no-open  # just start the server
"""
from __future__ import annotations

import argparse
import json
import re
import mimetypes
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

import requests

from scanner import discover as disc
from scanner.chains import drop_franchises
from scanner.pipeline import REPORTS, ROOT, Cancelled, load_env, run_scan, save_env

UI = ROOT / "ui"
UA = "RestaurantScout/1.0 (local restaurant website audit tool)"


# ---------------------------------------------------------------- scan job
class Job:
    def __init__(self):
        self.events: list[dict] = []
        self.cond = threading.Condition()
        self.cancel = threading.Event()
        self.running = False
        self.id = 0

    def emit(self, kind: str, data: dict) -> None:
        with self.cond:
            self.events.append({"i": len(self.events), "kind": kind, **data})
            self.cond.notify_all()

    def start(self, opts: dict) -> bool:
        with self.cond:
            if self.running:
                return False
            self.events, self.running = [], True
            self.cancel = threading.Event()
            self.id += 1
        threading.Thread(target=self._run, args=(opts,), daemon=True).start()
        return True

    def _run(self, opts):
        from team.activity import log as feed
        label = opts.get("label") or opts.get("location") or "an area"
        self.label = label
        feed("scout", f"Started scanning {label} ({opts.get('radius_mi', 1):g} mi)", "work")
        try:
            out, audits, meta = run_scan(opts, self.emit, self.cancel)
            feed("scout", f"Finished {label}: {len(audits)} restaurants, {sum(1 for a in audits if a.no_site)} with no real site, "
                          f"{len(meta.get('chains_skipped') or [])} chains skipped", "done")
        except Cancelled:
            self.emit("log", {"msg": "Scan stopped. Results so far were saved."})
        except Exception as e:  # show the problem in the app instead of a stack trace
            self.emit("error", {"msg": f"{type(e).__name__}: {e}"})
        finally:
            with self.cond:
                self.running = False
                self.events.append({"i": len(self.events), "kind": "end"})
                self.cond.notify_all()


JOB = Job()


class BuildQueue:
    """Builds sites one at a time in the background; the app polls /api/builds for progress."""

    def __init__(self):
        self.lock = threading.Lock()
        self.pending: list[tuple[str, str]] = []   # (scan_id, lead key)
        self.current: tuple[str, str] | None = None
        self.log: dict[str, list[str]] = {}
        self.errors: dict[str, str] = {}
        self.wake = threading.Event()
        threading.Thread(target=self._loop, daemon=True).start()

    def add(self, scan_id: str, keys: list[str]) -> int:
        with self.lock:
            n = 0
            for k in keys:
                if (scan_id, k) != self.current and (scan_id, k) not in self.pending:
                    self.pending.append((scan_id, k))
                    self.errors.pop(k, None)
                    self.log[k] = ["Waiting in line…"]
                    n += 1
        self.wake.set()
        return n

    def state(self, scan_id: str) -> dict:
        with self.lock:
            return {"current": self.current[1] if self.current and self.current[0] == scan_id else None,
                    "pending": [k for s, k in self.pending if s == scan_id],
                    "log": {k: v[-4:] for k, v in self.log.items()}, "errors": dict(self.errors)}

    def _loop(self):
        from builder.build import build_site
        while True:
            self.wake.wait()
            with self.lock:
                if not self.pending:
                    self.wake.clear()
                    continue
                self.current = self.pending.pop(0)
            scan_id, key = self.current
            try:
                # Picked while the scan is still running: its results are saved when it finishes, so wait.
                leads = REPORTS / scan_id / "leads.json"
                if not leads.exists() and JOB.running:
                    self.log.setdefault(key, []).append("Waiting for the scan to finish…")
                    while not leads.exists() and JOB.running:
                        time.sleep(2)
                    time.sleep(1)  # let the scan finish writing
                if not leads.exists():
                    raise ValueError("This scan didn't finish, so it has no saved results to build from. Run it again.")
                res = build_site(scan_id, key, emit=lambda kind, d: kind == "log" and self.log.setdefault(key, []).append(d["msg"]))
                from team.activity import log as feed
                feed("builder", f"Built {res['name']}: {res['new']['score']}/100 ({res.get('layout', '')} layout)", "done",
                     scan_id=scan_id, slug=res["slug"])
                from mailer.publish import republish_if_published
                republish_if_published(scan_id, res["slug"])   # the online preview shows the new version
            except ValueError as e:
                self.errors[key] = str(e)
                from team.activity import log as feed
                feed("builder", f"A build failed: {e}", "error")
            except KeyError:
                self.errors[key] = "That restaurant isn't in the saved scan results (it may have been skipped as a franchise)."
            except Exception as e:
                self.errors[key] = f"{type(e).__name__}: {e}"
            finally:
                with self.lock:
                    self.current = None


BUILDS = BuildQueue()


# ---------------------------------------------------------------- the city (team HQ)
CITY = {"meeting_busy": False}


def city_state() -> dict:
    import datetime as _dt
    from planner.plan import plan
    from team import activity, agents, chat, meeting, memos, metrics, quality
    m, q, p = metrics.gather(), quality.run(), plan()
    ideas = meeting.ideas()
    m["proposals_open"] = sum(1 for i in ideas if i["status"] == "proposed")
    m["quality_flags"] = q["summary"]["high"] + q["summary"]["medium"]
    with BUILDS.lock:
        cur = BUILDS.current
        pend = list(BUILDS.pending)
    cur_name = ""
    if cur:
        try:
            from builder.build import find_lead
            cur_name = find_lead(*cur)[0]["restaurant"]["name"]
        except Exception:
            cur_name = "a site"
    done = sum(1 for e in JOB.events if e.get("kind") == "result") if JOB.running else 0
    total = next((e.get("total") for e in reversed(JOB.events) if e.get("kind") == "found"), 0) if JOB.running else 0
    live = {"scan": {"running": JOB.running, "label": getattr(JOB, "label", ""), "done": done, "total": total},
            "build": {"current": cur_name, "pending": pend}, "meeting_busy": CITY["meeting_busy"], "chat_busy": bool(chat.BUSY)}
    from team import reports
    if not (reports.DAILY / f"{_dt.date.today().isoformat()}.json").exists():
        reports.get()          # the day's first visit: bots file their daily reports
    last = meeting.last_meeting_at()
    return {"agents": agents.status(live, p, m), "busy": sorted(chat.BUSY), "metrics": m, "quality": q,
            "ideas": sorted(ideas, key=lambda i: ({"proposed": 0, "approved": 1, "done": 2, "rejected": 3}.get(i["status"], 4), i.get("proposed", "")), reverse=False),
            "meetings": [{k: v for k, v in x.items() if k != "metrics"} for x in meeting.meetings(10)],
            "activity": activity.recent(50), "pipeline": p["pipeline"], "built_total": p.get("built_total", 0), "tasks": p["tasks"][:12], "task_count": len(p["tasks"]),
            "meeting_due": not last or (_dt.datetime.now() - last).days >= 7,
            "has_claude": bool(os.environ.get("ANTHROPIC_API_KEY")), "memos": memos.all_memos()[:30]}


# ---------------------------------------------------------------- helpers
_last_nominatim = [0.0]
_nom_lock = threading.Lock()


def nominatim(path: str, params: dict):
    """Free OpenStreetMap lookups for moving the map around (no Google charge).
    Their policy is max 1 request/second, so calls are spaced out."""
    with _nom_lock:
        wait = 1.05 - (time.time() - _last_nominatim[0])
        if wait > 0:
            time.sleep(wait)
        _last_nominatim[0] = time.time()
        r = requests.get(f"https://nominatim.openstreetmap.org/{path}", params={**params, "format": "json"},
                         headers={"User-Agent": UA, "Accept-Language": "en"}, timeout=15)
    r.raise_for_status()
    return r.json()


def short_label(addr: dict, fallback: str = "") -> str:
    city = addr.get("city") or addr.get("town") or addr.get("village") or addr.get("suburb") or addr.get("county")
    state = addr.get("state", "")
    abbrev = {"California": "CA", "New York": "NY", "Texas": "TX", "Washington": "WA", "Nevada": "NV",
              "Oregon": "OR", "Arizona": "AZ", "Hawaii": "HI", "Florida": "FL", "Illinois": "IL"}.get(state, state)
    hood = addr.get("neighbourhood") or addr.get("suburb")
    parts = [p for p in [hood if hood and hood != city else None, city, abbrev] if p]
    return ", ".join(parts) or fallback


def list_scans() -> list[dict]:
    out = []
    if not REPORTS.exists():
        return out
    for d in REPORTS.iterdir():
        f = d / "leads.json"
        if not f.exists():
            continue
        try:
            data = json.loads(f.read_text())
        except json.JSONDecodeError:
            continue
        data = drop_franchises(data)
        m, res = data.get("meta", {}), data.get("results", [])
        out.append({
            "id": d.name, "location": m.get("location", d.name), "lat": m.get("lat"), "lng": m.get("lng"),
            "radius_m": m.get("radius_m"), "when": m.get("finished") or m.get("started")
            or time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(f.stat().st_mtime)),
            "count": len(res),
            "no_site": sum(1 for a in res if a.get("site_status") in ("no_site", "social_only", "ordering_only", "directory_site", "down", "parked")),
            "strong": sum(1 for a in res if a.get("opportunity", 0) >= 60),
            "cancelled": m.get("cancelled", False),
        })
    out.sort(key=lambda s: s["when"], reverse=True)
    return out


def safe_scan_dir(scan_id: str) -> Path | None:
    d = (REPORTS / scan_id).resolve()
    return d if d.parent == REPORTS.resolve() and d.is_dir() else None


# ---------------------------------------------------------------- HTTP
class Handler(BaseHTTPRequestHandler):
    server_version = "RestaurantScout/1.0"

    def log_message(self, *a):  # keep the terminal quiet
        pass

    # -- responses
    def send_json(self, obj, code=200):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def send_page(self, html: str):
        body = ("<!DOCTYPE html><meta charset='utf-8'><title>Restaurant Scout</title>"
                "<body style='font:16px system-ui;max-width:560px;margin:80px auto;padding:0 20px;line-height:1.5'>" + html).encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def send_file(self, path: Path):
        if not path.is_file():
            return self.send_json({"error": "not found"}, 404)
        ctype = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        if path.suffix == ".csv":
            ctype = "text/csv"
        data = path.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        if path.suffix == ".csv":
            self.send_header("Content-Disposition", f'attachment; filename="{path.parent.name}-{path.name}"')
        self.end_headers()
        self.wfile.write(data)

    def body(self) -> dict:
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n) or b"{}") if n else {}

    def same_origin(self) -> bool:
        """Only the app's own page may change things (blocks other websites from poking this server)."""
        origin = self.headers.get("Origin")
        host = self.headers.get("Host", "")
        return origin is None or urlparse(origin).netloc == host

    # -- routes
    def do_GET(self):
        u = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        p = unquote(u.path)
        try:
            if p in ("/city", "/city.html"):
                return self.send_file(UI / "city.html")
            if p in ("/", "/index.html"):
                return self.send_file(UI / "index.html")
            if p.startswith("/ui/"):
                f = (UI / p[4:]).resolve()
                return self.send_file(f) if UI.resolve() in f.parents else self.send_json({}, 404)
            if p == "/reports/sites.html":
                from builder.reports import write_all_overview
                return self.send_file(write_all_overview())  # always fresh
            if p.startswith("/reports/"):
                parts = p.split("/", 3)
                d = safe_scan_dir(parts[2]) if len(parts) > 3 else None
                f = (d / parts[3]).resolve() if d else None
                return self.send_file(f) if f and d in f.parents else self.send_json({}, 404)
            if p == "/api/google/connect":   # off to Google's sign-in page; it comes back to /api/google/callback
                from mailer import google
                load_env(override=True)
                try:
                    url = google.auth_url(f"http://127.0.0.1:{self.server.server_address[1]}/api/google/callback")
                except google.NotConnected as e:
                    return self.send_page(f"<h2>{e}</h2><p><a href='/'>Back to Settings</a></p>")
                self.send_response(302)
                self.send_header("Location", url)
                self.end_headers()
                return
            if p == "/api/google/callback":
                from mailer import google
                if q.get("error"):
                    return self.send_page(f"<h2>Google sign-in was cancelled</h2><p>{q['error']}</p><p><a href='/'>Back to the app</a></p>")
                try:
                    vals = google.finish_sign_in(q.get("code", ""), q.get("state", ""))
                except google.NotConnected as e:
                    return self.send_page(f"<h2>Couldn't connect Google</h2><p>{e}</p><p><a href='/'>Back to the app</a></p>")
                save_env(vals)
                from team.activity import log as feed
                feed("planner", f"Connected to your Google account ({vals.get('GOOGLE_ACCOUNT_EMAIL') or 'Gmail'}): I'll watch for replies "
                     "and put calls on your calendar.", "done")
                threading.Thread(target=_inbox_once, daemon=True).start()
                return self.send_page("<h2>Google is connected ✓</h2><p>Restaurant Scout can now see replies from the restaurants you "
                                      "email and put calls on your Google Calendar. It never sends email.</p>"
                                      "<p><a href='/'>Back to the app</a></p>")
            if p == "/api/city":
                return self.send_json(city_state())
            if p == "/api/city/stage":   # the leads behind one pipeline bubble
                from planner import plan as pl
                load_env(override=True)
                try:
                    return self.send_json(pl.stage_items(q.get("stage", "")))
                except ValueError as e:
                    return self.send_json({"error": str(e)}, 400)
            if p == "/api/city/daily":
                import datetime as _dt
                from team import reports
                day = _dt.date.fromisoformat(q["date"]) if re.fullmatch(r"\d{4}-\d\d-\d\d", q.get("date", "")) else None
                return self.send_json({**reports.get(day, refresh=q.get("refresh") == "1"), "days": reports.days()})
            if p == "/api/city/chat":
                from team import chat
                return self.send_json({"history": chat.history(q.get("agent", "manager"))})
            if p == "/api/plan":
                from planner.plan import plan
                return self.send_json(plan())
            if p == "/api/meeting.ics":
                from planner.plan import ics
                d, slug = safe_scan_dir(q.get("scan_id", "")), q.get("slug", "")
                if not d or not re.fullmatch(r"[a-z0-9-]+", slug):
                    return self.send_json({"error": "not found"}, 404)
                try:
                    body = ics(d.name, slug).encode()
                except (FileNotFoundError, KeyError):
                    return self.send_json({"error": "No meeting booked for this restaurant"}, 404)
                self.send_response(200)
                self.send_header("Content-Type", "text/calendar; charset=utf-8")
                self.send_header("Content-Disposition", f'attachment; filename="meeting-{slug}.ics"')
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            if p == "/api/state":
                load_env(override=True)
                return self.send_json({
                    "has_key": bool(os.environ.get("GOOGLE_PLACES_API_KEY")),
                    "key_hint": (os.environ.get("GOOGLE_PLACES_API_KEY") or "")[-4:],
                    "has_anthropic": bool(os.environ.get("ANTHROPIC_API_KEY")),
                    "anthropic_hint": (os.environ.get("ANTHROPIC_API_KEY") or "")[-4:],
                    "profile": {k: os.environ.get(v, "") for k, v in (("from_name", "SCOUT_FROM_NAME"),
                                ("from_business", "SCOUT_FROM_BUSINESS"), ("from_email", "SCOUT_FROM_EMAIL"),
                                ("from_phone", "SCOUT_FROM_PHONE"), ("from_address", "SCOUT_FROM_ADDRESS"),
                                ("calendar", "SCOUT_CALENDAR_URL"), ("preview_base", "SCOUT_PREVIEW_BASE"),
                                ("meet", "SCOUT_MEET_URL"))} | {"meet": os.environ.get("SCOUT_MEET_URL") or os.environ.get("SCOUT_ZOOM_URL", "")},
                    "has_brave": bool(os.environ.get("BRAVE_SEARCH_API_KEY")),
                    "google": google_status(),
                    "previews": previews_status(),
                    "brave_hint": (os.environ.get("BRAVE_SEARCH_API_KEY") or "")[-4:],
                    "max_google_calls": int(os.environ.get("SCOUT_MAX_GOOGLE_CALLS") or 40),
                    "running": JOB.running, "job": JOB.id,
                    "home": os.environ.get("SCOUT_HOME", ""),
                })
            if p == "/api/geocode":
                res = nominatim("search", {"q": q.get("q", ""), "limit": 1, "addressdetails": 1})
                if not res:
                    return self.send_json({"error": "Couldn't find that place"}, 404)
                r = res[0]
                return self.send_json({"lat": float(r["lat"]), "lng": float(r["lon"]),
                                       "label": short_label(r.get("address", {}), q.get("q", ""))})
            if p == "/api/reverse":
                r = nominatim("reverse", {"lat": q["lat"], "lon": q["lng"], "zoom": 14, "addressdetails": 1})
                return self.send_json({"label": short_label(r.get("address", {}), f"{float(q['lat']):.4f}, {float(q['lng']):.4f}")})
            if p == "/api/scans":
                return self.send_json(list_scans())
            if p.startswith("/api/scans/"):
                d = safe_scan_dir(p.split("/")[3])
                if not d:
                    return self.send_json({"error": "not found"}, 404)
                data = drop_franchises(json.loads((d / "leads.json").read_text()))
                st = d / "status.json"
                data["status"] = json.loads(st.read_text()) if st.exists() else {}
                data["id"] = d.name
                from builder.build import list_builds
                data["builds"] = list_builds(d.name)
                return self.send_json(data)
            if p.startswith("/api/builds/"):
                from builder.build import list_builds
                sid = p.split("/")[3]
                if not safe_scan_dir(sid):
                    return self.send_json({"error": "not found"}, 404)
                return self.send_json({**BUILDS.state(sid), "builds": list_builds(sid)})
            if p == "/api/events":
                return self.stream(int(q.get("since", 0)))
            return self.send_json({"error": "not found"}, 404)
        except requests.RequestException as e:
            return self.send_json({"error": f"Map lookup failed: {type(e).__name__}"}, 502)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def stream(self, since: int):
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        i = since
        try:
            while True:
                with JOB.cond:
                    while i >= len(JOB.events):
                        if not JOB.cond.wait(timeout=15):
                            break
                    batch = JOB.events[i:]
                if not batch:
                    self.wfile.write(b": ping\n\n")
                    self.wfile.flush()
                    continue
                for ev in batch:
                    self.wfile.write(f"data: {json.dumps(ev)}\n\n".encode())
                    i += 1
                self.wfile.flush()
                if batch[-1]["kind"] == "end":
                    return
        except (BrokenPipeError, ConnectionResetError):
            return

    def do_POST(self):
        if not self.same_origin():
            return self.send_json({"error": "forbidden"}, 403)
        p = unquote(urlparse(self.path).path)
        b = self.body()
        if p == "/api/scan":
            lat, lng = float(b["lat"]), float(b["lng"])
            opts = {
                "location": f"{lat},{lng}", "label": b.get("label") or f"{lat:.4f}, {lng:.4f}",
                "radius_mi": max(0.1, min(float(b.get("radius_mi", 1)), 25)),
                "include_chains": bool(b.get("include_chains")), "render": bool(b.get("render", True)),
                "max_google_calls": int(b.get("max_google_calls") or 40), "only": "all",
            }
            ok = JOB.start(opts)
            return self.send_json({"ok": ok, "job": JOB.id} if ok else {"error": "A scan is already running"},
                                  200 if ok else 409)
        if p == "/api/cancel":
            JOB.cancel.set()
            return self.send_json({"ok": True})
        if p == "/api/settings":
            vals = {}
            if "google_key" in b:
                vals["GOOGLE_PLACES_API_KEY"] = (b["google_key"] or "").strip()
            for k, env in (("from_name", "SCOUT_FROM_NAME"), ("from_business", "SCOUT_FROM_BUSINESS"),
                           ("from_email", "SCOUT_FROM_EMAIL"), ("from_phone", "SCOUT_FROM_PHONE"),
                           ("from_address", "SCOUT_FROM_ADDRESS"), ("calendar", "SCOUT_CALENDAR_URL"),
                           ("preview_base", "SCOUT_PREVIEW_BASE"), ("meet", "SCOUT_MEET_URL")):
                if k in b:
                    vals[env] = " ".join(str(b[k] or "").split())[:300]
            if b.get("anthropic_key"):
                vals["ANTHROPIC_API_KEY"] = b["anthropic_key"].strip()
            if "brave_key" in b:
                vals["BRAVE_SEARCH_API_KEY"] = (b["brave_key"] or "").strip()
            if "max_google_calls" in b:
                vals["SCOUT_MAX_GOOGLE_CALLS"] = str(int(b["max_google_calls"]))
            if "home" in b:
                vals["SCOUT_HOME"] = b["home"]
            save_env(vals)
            return self.send_json({"ok": True})
        if p == "/api/build":
            if not safe_scan_dir(b.get("scan_id", "")):
                return self.send_json({"error": "Scan not found"}, 404)
            keys = [k for k in (b.get("keys") or []) if isinstance(k, str)][:50]
            return self.send_json({"ok": True, "queued": BUILDS.add(b["scan_id"], keys)})
        if p.startswith("/api/city/"):
            from team import chat, meeting, memos
            load_env(override=True)
            if p == "/api/city/memo":
                if b.get("delete"):
                    memos.remove(str(b["delete"]))
                    return self.send_json({"ok": True})
                try:
                    return self.send_json(memos.add(str(b.get("text", ""))))
                except ValueError as e:
                    return self.send_json({"error": str(e)}, 400)
            if p == "/api/city/chat":
                txt = str(b.get("text", "")).strip()[:4000]
                if not txt:
                    return self.send_json({"error": "Say something"}, 400)
                try:
                    return self.send_json(chat.ask(b.get("agent", "manager"), txt))
                except KeyError:
                    return self.send_json({"error": "No such bot"}, 404)
            if p == "/api/city/clear":
                chat.clear(b.get("agent", ""))
                return self.send_json({"ok": True})
            if p == "/api/city/meeting":
                if CITY["meeting_busy"]:
                    return self.send_json({"error": "A meeting is already going"}, 409)
                CITY["meeting_busy"] = True
                try:
                    return self.send_json(meeting.hold(b.get("kind", "weekly"), str(b.get("topic", ""))[:300],
                                                       use_claude=b.get("claude", True)))
                finally:
                    CITY["meeting_busy"] = False
            if p == "/api/city/meeting/say":
                txt = str(b.get("text", "")).strip()
                if not txt:
                    return self.send_json({"error": "Say something first"}, 400)
                try:
                    return self.send_json(meeting.respond(str(b.get("id", "")), txt))
                except KeyError:
                    return self.send_json({"error": "That meeting isn't saved"}, 404)
            if p == "/api/city/idea":
                try:
                    it = meeting.decide(b.get("id", ""), b.get("decision", ""), str(b.get("note", "")))
                except KeyError:
                    return self.send_json({"error": "Idea not found"}, 404)
                return self.send_json({**it, "task": meeting.task_prompt(it)})
            return self.send_json({"error": "not found"}, 404)
        if p == "/api/google/save":
            vals = {k: " ".join(str(b.get(f) or "").split()) for k, f in
                    (("GOOGLE_OAUTH_CLIENT_ID", "client_id"), ("GOOGLE_OAUTH_CLIENT_SECRET", "client_secret")) if f in b}
            if b.get("disconnect"):
                vals.update(GOOGLE_REFRESH_TOKEN="", GOOGLE_ACCOUNT_EMAIL="")
            save_env(vals)
            from mailer import google
            return self.send_json(google.status())
        if p == "/api/previews/setup":
            from mailer import publish
            load_env(override=True)
            try:
                vals = publish.setup(str(b.get("token", "")), os.environ.get("SCOUT_FROM_BUSINESS", ""))
            except RuntimeError as e:
                return self.send_json({"error": str(e)}, 400)
            save_env(vals)
            drafts = _draft_keys()
            threading.Thread(target=_link_drafts, args=(drafts,), daemon=True).start()
            return self.send_json({"base": vals["SCOUT_PREVIEW_BASE"], "drafts": len(drafts)})
        if p == "/api/inbox/check":
            from mailer import inbox
            load_env(override=True)
            return self.send_json(inbox.check())
        if p in ("/api/meeting", "/api/outcome", "/api/followed_up"):
            from planner import plan as pl
            d, slug = safe_scan_dir(b.get("scan_id", "")), b.get("slug", "")
            if not d or not re.fullmatch(r"[a-z0-9-]+", slug) or not (d / "sites" / slug / "build.json").exists():
                return self.send_json({"error": "Build that site first"}, 404)
            load_env(override=True)
            try:
                if p == "/api/meeting":
                    return self.send_json(pl.book(d.name, slug, b["when"], int(b.get("minutes") or 20), str(b.get("notes", "")),
                                                  send_invite=bool(b.get("send_invite"))))
                if p == "/api/outcome":
                    return self.send_json(pl.set_outcome(d.name, slug, b.get("outcome", "")))
                return self.send_json(pl.mark_followed_up(d.name, slug))
            except (KeyError, ValueError):
                return self.send_json({"error": "Pick a date and time"}, 400)
            except FileNotFoundError:
                return self.send_json({"error": "Draft the email first"}, 404)
        if p in ("/api/email", "/api/email/save", "/api/email/find"):
            from mailer import draft as mail
            d = safe_scan_dir(b.get("scan_id", ""))
            slug = b.get("slug", "")
            if not d or not re.fullmatch(r"[a-z0-9-]+", slug) or not (d / "sites" / slug / "build.json").exists():
                return self.send_json({"error": "Build that site first"}, 404)
            load_env(override=True)
            try:
                if p == "/api/email":
                    try:
                        return self.send_json(mail.draft(d.name, slug, use_claude=b.get("claude", True)))
                    except mail.SenderMissing as e:
                        return self.send_json({"error": str(e), "code": "sender_missing", "missing": e.missing,
                                               "banner": mail.SENDER_MESSAGE}, 400)
                if p == "/api/email/find":
                    return self.send_json(mail.find_address(d.name, slug))
                to = b.get("to")
                to = str(to)[:300] if isinstance(to, str) else None
                return self.send_json(mail.save_edit(d.name, slug, str(b.get("subject", ""))[:300],
                                                     str(b.get("body", ""))[:20000], b.get("status"), to))
            except FileNotFoundError:
                return self.send_json({"error": "Draft the email first"}, 404)
        if p.startswith("/api/scans/") and p.endswith("/lead"):
            d = safe_scan_dir(p.split("/")[3])
            if not d:
                return self.send_json({"error": "not found"}, 404)
            st = d / "status.json"
            data = json.loads(st.read_text()) if st.exists() else {}
            entry = data.setdefault(b["key"], {})
            for k in ("status", "note"):
                if k in b:
                    entry[k] = b[k]
            if b.get("layout") in ("", "bold", "editorial", "cozy", "market"):
                entry["layout"] = b["layout"]
            if "brand_notes" in b:  # small brand details for the builder ("their logo's joined TT is the signature")
                entry["brand_notes"] = " ".join(str(b["brand_notes"] or "").split())[:800]
            # their logo / a photo of their menu, uploaded by you: used ahead of anything the builder finds
            for what, limit in (("logo", 5_000_000), ("menu", 10_000_000)):
                if b.get(f"{what}_remove"):
                    entry.pop(f"{what}_file", None)
                if not b.get(f"{what}_data"):
                    continue
                import base64
                import io
                m = re.fullmatch(r"data:image/(png|jpeg|jpg|webp|gif|svg\+xml);base64,([A-Za-z0-9+/=\s]+)", str(b[f"{what}_data"]))
                raw = base64.b64decode(m.group(2)) if m else b""
                if not raw or len(raw) > limit or (what == "menu" and m.group(1) == "svg+xml"):
                    return self.send_json({"error": f"Use a PNG, JPG or WebP {what} under {limit // 1_000_000} MB"}, 400)
                ext = {"jpeg": ".jpg", "jpg": ".jpg", "svg+xml": ".svg"}.get(m.group(1), "." + m.group(1))
                if ext != ".svg":
                    try:
                        from PIL import Image
                        Image.open(io.BytesIO(raw)).verify()
                    except Exception:
                        return self.send_json({"error": "That file isn't an image we can read"}, 400)
                brand = d / "brand"
                brand.mkdir(exist_ok=True)
                safe_key = re.sub(r"[^A-Za-z0-9_-]", "", b["key"])[:80] or "lead"
                for old_f in brand.glob(f"{safe_key}-{what}.*"):
                    old_f.unlink()
                (brand / f"{safe_key}-{what}{ext}").write_bytes(raw)
                entry[f"{what}_file"] = f"{safe_key}-{what}{ext}"
            if "links" in b:  # links you found (Instagram bio, Tock, menu...) for the site builder
                entry["links"] = [u.strip() for u in b["links"] if isinstance(u, str) and u.strip().startswith("http")][:20]
            entry["updated"] = time.strftime("%Y-%m-%d %H:%M")
            st.write_text(json.dumps(data, indent=1))
            return self.send_json({"ok": True, "logo_file": entry.get("logo_file", ""), "menu_file": entry.get("menu_file", "")})
        if p.startswith("/api/scans/") and p.endswith("/delete"):
            d = safe_scan_dir(p.split("/")[3])
            if d:
                shutil.rmtree(d)
            return self.send_json({"ok": True})
        return self.send_json({"error": "not found"}, 404)


# ---------------------------------------------------------------- launch
def free_port(preferred=8765) -> int:
    for port in [preferred] + list(range(preferred + 1, preferred + 40)):
        with socket.socket() as s:
            # same rule as the server itself: closed connections from an open browser tab (TIME_WAIT) don't block
            # the port, so restarting keeps the app on 8765 and open tabs keep working
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                s.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    return 0


def open_window(url: str) -> None:
    """Open as its own app window (Chrome/Edge 'app mode') when available, else the default browser."""
    if sys.platform == "darwin":
        for app in ("Google Chrome", "Microsoft Edge", "Brave Browser", "Chromium"):
            if Path(f"/Applications/{app}.app").exists():
                subprocess.Popen(["open", "-na", app, "--args", f"--app={url}", "--window-size=1440,920"])
                return
    elif sys.platform.startswith("win"):
        for exe in (r"C:\Program Files\Google\Chrome\Application\chrome.exe",
                    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"):
            if Path(exe).exists():
                subprocess.Popen([exe, f"--app={url}", "--window-size=1440,920"])
                return
    webbrowser.open(url)


def google_status() -> dict:
    from mailer import google, inbox
    return {**google.status(), "last_check": inbox.STATE["last"], "checking": inbox.STATE["running"],
            "check_error": inbox.STATE["error"], "every_min": INBOX_EVERY // 60}


def previews_status() -> dict:
    from mailer import publish
    return {"ready": publish.ready(), "base": publish.base(), "count": len(publish.registry())}


def _draft_keys() -> list[tuple[str, str]]:
    from builder.build import list_builds
    from planner.plan import scans
    return [(d.name, b["slug"]) for d in scans() for b in list_builds(d.name).values()
            if (b.get("email") or {}).get("status", "") == "draft"]


def _link_drafts(keys: list[tuple[str, str]]) -> None:
    """After previews are set up: publish each drafted site and add its link to the draft."""
    from mailer.draft import add_preview_link
    from team.activity import log as feed
    n = 0
    for scan_id, slug in keys:
        try:
            n += bool(add_preview_link(scan_id, slug))
        except Exception as e:
            feed("writer", f"Couldn't add a preview link to {slug}: {str(e)[:100]}", "error")
    if keys:
        feed("writer", f"Previews are online: added the preview link to {n} drafted email{'s' if n != 1 else ''}.", "done")


INBOX_EVERY = 600   # seconds between automatic reply checks


def _inbox_once():
    from mailer import google, inbox
    load_env(override=True)
    if google.connected():
        try:
            inbox.check()
        except Exception as e:   # never let the background check take the app down
            inbox.STATE["error"] = str(e)[:200]


def _inbox_loop():
    import time as _t
    _t.sleep(20)
    while True:
        _inbox_once()
        _t.sleep(INBOX_EVERY)


def main():
    ap = argparse.ArgumentParser(description="Restaurant Scout desktop app")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--no-open", action="store_true")
    args = ap.parse_args()
    load_env()
    REPORTS.mkdir(exist_ok=True)
    port = free_port(args.port)
    srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    srv.daemon_threads = True
    url = f"http://127.0.0.1:{port}/"
    print(f"Restaurant Scout is running at {url}")
    print("Keep this window open while you use the app. Close it (or press Ctrl+C) to quit.")
    if not args.no_open:
        threading.Timer(0.6, open_window, args=(url,)).start()
    threading.Thread(target=_inbox_loop, daemon=True).start()   # watches Gmail for replies when Google is connected
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nBye!")


if __name__ == "__main__":
    main()
