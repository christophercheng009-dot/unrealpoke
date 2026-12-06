"""Your Google account: read replies in Gmail and put sales calls on Google Calendar.

One sign-in (Settings -> Google account) with your own Google Cloud OAuth client (type "Desktop app"):
  - Gmail, read-only: only searches for mail to and from the restaurants you emailed. Nothing is ever sent.
  - Calendar: creates the event for a booked call with its own Google Meet link, and checks when you're free.
The client ID/secret and the sign-in token live only in .env (GOOGLE_OAUTH_CLIENT_ID, GOOGLE_OAUTH_CLIENT_SECRET,
GOOGLE_REFRESH_TOKEN). While the OAuth app is in Google's "Testing" mode the sign-in lasts about 7 days; the app
then asks you to reconnect.
Plain HTTPS with requests: no extra packages."""
from __future__ import annotations

import base64
import datetime as dt
import os
import secrets
import time
import uuid
from urllib.parse import urlencode

import requests

SCOPES = ["https://www.googleapis.com/auth/gmail.readonly",
          "https://www.googleapis.com/auth/calendar.events",
          "https://www.googleapis.com/auth/calendar.freebusy",
          "openid", "email"]
AUTH = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN = "https://oauth2.googleapis.com/token"
GMAIL = "https://gmail.googleapis.com/gmail/v1/users/me"
CAL = "https://www.googleapis.com/calendar/v3"

_state: dict = {"pending": {}, "access": "", "expires": 0.0}


class NotConnected(RuntimeError):
    pass


def client() -> tuple[str, str]:
    return os.environ.get("GOOGLE_OAUTH_CLIENT_ID", "").strip(), os.environ.get("GOOGLE_OAUTH_CLIENT_SECRET", "").strip()


def connected() -> bool:
    return bool(all(client()) and os.environ.get("GOOGLE_REFRESH_TOKEN"))


def status() -> dict:
    cid, sec = client()
    return {"has_client": bool(cid and sec), "connected": connected(), "account": os.environ.get("GOOGLE_ACCOUNT_EMAIL", ""),
            "error": _state.get("error", "")}


# ---------------------------------------------------------------- sign-in
def auth_url(redirect_uri: str) -> str:
    cid, sec = client()
    if not (cid and sec):
        raise NotConnected("Paste your Google OAuth client ID and secret first")
    st = secrets.token_urlsafe(16)
    _state["pending"][st] = redirect_uri
    return AUTH + "?" + urlencode({"client_id": cid, "redirect_uri": redirect_uri, "response_type": "code",
                                   "scope": " ".join(SCOPES), "access_type": "offline", "prompt": "consent",
                                   "include_granted_scopes": "true", "state": st})


def finish_sign_in(code: str, st: str) -> dict:
    """Swap the code Google sent back for a long-lived token. Returns the values to save in .env."""
    redirect = _state["pending"].pop(st, None)
    if not redirect:
        raise NotConnected("That sign-in link expired. Click Connect again.")
    cid, sec = client()
    r = requests.post(TOKEN, data={"code": code, "client_id": cid, "client_secret": sec, "redirect_uri": redirect,
                                   "grant_type": "authorization_code"}, timeout=20)
    d = r.json()
    if r.status_code != 200 or not d.get("refresh_token"):
        raise NotConnected(f"Google said: {d.get('error_description') or d.get('error') or r.status_code}")
    _state.update(access=d["access_token"], expires=time.time() + d.get("expires_in", 3600) - 60, error="")
    email = ""
    try:
        email = requests.get(GMAIL + "/profile", headers={"Authorization": f"Bearer {d['access_token']}"},
                             timeout=15).json().get("emailAddress", "")
    except (requests.RequestException, ValueError):
        pass
    return {"GOOGLE_REFRESH_TOKEN": d["refresh_token"], "GOOGLE_ACCOUNT_EMAIL": email}


def _token() -> str:
    if not connected():
        raise NotConnected("Google account not connected (Settings -> Google account)")
    if _state["access"] and time.time() < _state["expires"]:
        return _state["access"]
    cid, sec = client()
    r = requests.post(TOKEN, data={"client_id": cid, "client_secret": sec, "grant_type": "refresh_token",
                                   "refresh_token": os.environ["GOOGLE_REFRESH_TOKEN"]}, timeout=20)
    d = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
    if r.status_code != 200:
        _state["error"] = ("Your Google sign-in expired (test apps sign out after about 7 days). Reconnect in Settings."
                           if d.get("error") == "invalid_grant" else f"Google sign-in failed: {d.get('error') or r.status_code}")
        raise NotConnected(_state["error"])
    _state.update(access=d["access_token"], expires=time.time() + d.get("expires_in", 3600) - 60, error="")
    return _state["access"]


def _call(method: str, url: str, **kw) -> dict:
    r = requests.request(method, url, headers={"Authorization": f"Bearer {_token()}"}, timeout=30, **kw)
    if r.status_code == 401:   # token revoked mid-way: try once more with a fresh one
        _state["access"] = ""
        r = requests.request(method, url, headers={"Authorization": f"Bearer {_token()}"}, timeout=30, **kw)
    if r.status_code >= 400:
        raise RuntimeError(f"Google API {r.status_code}: {r.text[:200]}")
    return r.json() if r.text else {}


# ---------------------------------------------------------------- Gmail (read-only)
def search(q: str, n: int = 20) -> list[str]:
    return [m["id"] for m in _call("GET", GMAIL + "/messages", params={"q": q, "maxResults": n}).get("messages", [])]


def thread(thread_id: str) -> list[dict]:
    return [_parse(m) for m in _call("GET", f"{GMAIL}/threads/{thread_id}", params={"format": "full"}).get("messages", [])]


def message(msg_id: str) -> dict:
    return _parse(_call("GET", f"{GMAIL}/messages/{msg_id}", params={"format": "full"}))


def _parse(m: dict) -> dict:
    h = {x["name"].lower(): x["value"] for x in (m.get("payload") or {}).get("headers", [])}

    def text(part: dict) -> str:
        if part.get("mimeType") == "text/plain" and (part.get("body") or {}).get("data"):
            return base64.urlsafe_b64decode(part["body"]["data"] + "==").decode("utf-8", "replace")
        return next((t for t in (text(p) for p in part.get("parts", []) or []) if t), "")

    body = text(m.get("payload") or {})
    # keep what they wrote, not the quoted email below it
    for cut in ("\nOn ", "\n> ", "\n-----Original Message", "\n________________________________"):
        i = body.find(cut)
        if i > 40:
            body = body[:i]
    return {"id": m["id"], "thread": m.get("threadId", ""), "from": h.get("from", ""), "to": h.get("to", ""),
            "subject": h.get("subject", ""), "at": dt.datetime.fromtimestamp(int(m.get("internalDate", "0")) / 1000).isoformat(timespec="seconds"),
            "snippet": m.get("snippet", ""), "text": body.strip()[:4000], "labels": m.get("labelIds", [])}


def thread_link(thread_id: str) -> str:
    acct = os.environ.get("GOOGLE_ACCOUNT_EMAIL", "")
    return f"https://mail.google.com/mail/u/?authuser={acct}#all/{thread_id}" if acct else f"https://mail.google.com/mail/u/0/#all/{thread_id}"


# ---------------------------------------------------------------- Calendar
def _iso(t: dt.datetime) -> str:
    return (t if t.tzinfo else t.astimezone()).isoformat(timespec="seconds")


def busy(start: dt.datetime, end: dt.datetime) -> list[tuple[dt.datetime, dt.datetime]]:
    d = _call("POST", CAL + "/freeBusy", json={"timeMin": _iso(start), "timeMax": _iso(end), "items": [{"id": "primary"}]})
    out = []
    for b in ((d.get("calendars") or {}).get("primary") or {}).get("busy", []):
        out.append((dt.datetime.fromisoformat(b["start"].replace("Z", "+00:00")).astimezone().replace(tzinfo=None),
                    dt.datetime.fromisoformat(b["end"].replace("Z", "+00:00")).astimezone().replace(tzinfo=None)))
    return out


def create_event(summary: str, start: dt.datetime, minutes: int, description: str, attendee: str = "",
                 send_invite: bool = False) -> dict:
    """An event on your calendar with its own Google Meet link. The restaurant only gets an invite if you ask."""
    body = {"summary": summary, "description": description,
            "start": {"dateTime": _iso(start)}, "end": {"dateTime": _iso(start + dt.timedelta(minutes=minutes))},
            "conferenceData": {"createRequest": {"requestId": uuid.uuid4().hex, "conferenceSolutionKey": {"type": "hangoutsMeet"}}},
            "reminders": {"useDefault": False, "overrides": [{"method": "popup", "minutes": 30}]}}
    if attendee and send_invite:
        body["attendees"] = [{"email": attendee}]
    ev = _call("POST", CAL + "/calendars/primary/events",
               params={"conferenceDataVersion": 1, "sendUpdates": "all" if send_invite else "none"}, json=body)
    return {"id": ev.get("id", ""), "link": ev.get("htmlLink", ""), "meet": ev.get("hangoutLink", "")}


def move_event(event_id: str, start: dt.datetime, minutes: int) -> dict:
    ev = _call("PATCH", f"{CAL}/calendars/primary/events/{event_id}", params={"sendUpdates": "none"},
               json={"start": {"dateTime": _iso(start)}, "end": {"dateTime": _iso(start + dt.timedelta(minutes=minutes))}})
    return {"id": ev.get("id", ""), "link": ev.get("htmlLink", ""), "meet": ev.get("hangoutLink", "")}


def get_event(event_id: str) -> dict:
    """{} if it was deleted. Otherwise status ('confirmed' / 'cancelled') and the current start time."""
    try:
        ev = _call("GET", f"{CAL}/calendars/primary/events/{event_id}")
    except RuntimeError as e:
        if "404" in str(e) or "410" in str(e):
            return {}
        raise
    s = (ev.get("start") or {}).get("dateTime", "")
    start = dt.datetime.fromisoformat(s.replace("Z", "+00:00")).astimezone().replace(tzinfo=None) if s else None
    return {"status": ev.get("status", ""), "start": start, "meet": ev.get("hangoutLink", "")}
