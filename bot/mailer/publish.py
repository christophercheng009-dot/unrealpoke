"""Put preview sites online so every outreach email can link to one. Free Netlify hosting, fully automatic.

Setup once: paste a Netlify personal access token in Settings. The app creates one private-ish site for all previews
(https://<name>.netlify.app) and from then on:
  - drafting an email publishes that restaurant's preview first and puts the link in the email;
  - rebuilding a published site republishes it;
  - "not interested" or "unsubscribe" takes their preview down.
Each preview lives at an unguessable address (/goki-3fa9c2e1b0/) and is hidden from search engines (noindex
everywhere, robots.txt disallows all), so only the person you email finds it. Only the site itself is uploaded
(index.html and its images): never build.json, email.json or the change report.
Uploads only the files Netlify doesn't already have (it deduplicates by SHA-1), so republishing is quick."""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import re
import secrets
import threading
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent
REPORTS = ROOT / "reports"
REGISTRY = REPORTS / "previews.json"
API = "https://api.netlify.com/api/v1"
_lock = threading.Lock()


def token() -> str:
    return os.environ.get("NETLIFY_TOKEN", "").strip()


def ready() -> bool:
    return bool(token() and os.environ.get("NETLIFY_SITE_ID"))


def base() -> str:
    return os.environ.get("SCOUT_PREVIEW_BASE", "").rstrip("/")


def _h() -> dict:
    return {"Authorization": f"Bearer {token()}"}


def registry() -> dict:
    try:
        return json.loads(REGISTRY.read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def _save(reg: dict) -> None:
    REGISTRY.parent.mkdir(parents=True, exist_ok=True)
    REGISTRY.write_text(json.dumps(reg, indent=1))


def link_for(scan_id: str, slug: str) -> str:
    e = registry().get(f"{scan_id}|{slug}")
    return f"{base()}/{e['id']}/" if e and base() else ""


# ---------------------------------------------------------------- one-time setup
def setup(tok: str, business: str = "") -> dict:
    """Check the token and create the previews site. Returns the values to save in .env."""
    tok = tok.strip()
    r = requests.get(f"{API}/user", headers={"Authorization": f"Bearer {tok}"}, timeout=20)
    if r.status_code != 200:
        raise RuntimeError("Netlify didn't accept that token. Make a new one at app.netlify.com → User settings → "
                           "Applications → Personal access tokens.")
    stem = re.sub(r"[^a-z0-9]+", "-", (business or "restaurant").lower()).strip("-")[:30] or "restaurant"
    name = f"{stem}-previews-{secrets.token_hex(3)}"
    r = requests.post(f"{API}/sites", headers={"Authorization": f"Bearer {tok}"}, json={"name": name}, timeout=30)
    if r.status_code not in (200, 201):
        raise RuntimeError(f"Couldn't create the previews site on Netlify ({r.status_code}): {r.text[:150]}")
    site = r.json()
    url = (site.get("ssl_url") or site.get("url") or f"https://{name}.netlify.app").rstrip("/")
    return {"NETLIFY_TOKEN": tok, "NETLIFY_SITE_ID": site["id"], "SCOUT_PREVIEW_BASE": url}


# ---------------------------------------------------------------- deploy
NOINDEX = '<meta name="robots" content="noindex, nofollow">'


def _files(reg: dict) -> dict[str, bytes | Path]:
    biz = os.environ.get("SCOUT_FROM_BUSINESS") or os.environ.get("SCOUT_FROM_NAME") or "Restaurant Scout"
    files: dict[str, bytes | Path] = {
        "/index.html": (f"<!DOCTYPE html><meta charset='utf-8'>{NOINDEX}<title>Website previews</title>"
                        f"<body style='font:16px system-ui;margin:80px auto;max-width:520px;padding:0 20px'>"
                        f"<p>Website previews by {biz}. Use the link from your email to see yours.</p>").encode(),
        "/robots.txt": b"User-agent: *\nDisallow: /\n",
        "/_headers": b"/*\n  X-Robots-Tag: noindex, nofollow\n  Referrer-Policy: no-referrer\n",
    }
    for e in reg.values():
        d = REPORTS / e["scan_id"] / "sites" / e["slug"]
        if not (d / "index.html").exists():
            continue
        html = (d / "index.html").read_text(encoding="utf-8")
        html = html.replace("<head>", "<head>\n" + NOINDEX, 1) if NOINDEX not in html else html
        files[f"/{e['id']}/index.html"] = html.encode("utf-8")
        for img in sorted((d / "images").glob("*")) if (d / "images").exists() else []:
            if img.is_file() and img.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp", ".svg", ".gif"):
                files[f"/{e['id']}/images/{img.name}"] = img
    return files


def deploy() -> dict:
    """Send the current set of published previews to Netlify (only new or changed files are uploaded)."""
    if not ready():
        raise RuntimeError("Previews aren't set up: add a Netlify token in Settings")
    with _lock:
        files = _files(registry())
        body = {p: (v if isinstance(v, bytes) else v.read_bytes()) for p, v in files.items()}
        digest = {p: hashlib.sha1(b).hexdigest() for p, b in body.items()}
        r = requests.post(f"{API}/sites/{os.environ['NETLIFY_SITE_ID']}/deploys", headers=_h(), json={"files": digest}, timeout=60)
        if r.status_code not in (200, 201):
            raise RuntimeError(f"Netlify deploy failed ({r.status_code}): {r.text[:150]}")
        dep = r.json()
        need = set(dep.get("required") or [])
        sent = 0
        for p, b in body.items():
            if digest[p] in need:
                u = requests.put(f"{API}/deploys/{dep['id']}/files{requests.utils.quote(p)}",
                                 headers={**_h(), "Content-Type": "application/octet-stream"}, data=b, timeout=120)
                if u.status_code >= 400:
                    raise RuntimeError(f"Upload of {p} failed ({u.status_code})")
                need.discard(digest[p])
                sent += 1
        return {"deploy": dep["id"], "files": len(body), "uploaded": sent}


def publish(scan_id: str, slug: str) -> str:
    """Make sure this restaurant's preview is online. Returns its link."""
    key = f"{scan_id}|{slug}"
    reg = registry()
    if key not in reg:
        stem = re.sub(r"-[0-9a-f]{6}$", "", slug)[:40]
        reg[key] = {"id": f"{stem}-{secrets.token_hex(5)}", "scan_id": scan_id, "slug": slug}
    reg[key]["published"] = dt.datetime.now().isoformat(timespec="seconds")
    _save(reg)
    deploy()
    return link_for(scan_id, slug)


def republish_if_published(scan_id: str, slug: str) -> None:
    if ready() and f"{scan_id}|{slug}" in registry():
        try:
            publish(scan_id, slug)
        except Exception:
            pass


def unpublish(scan_id: str, slug: str) -> bool:
    """Take a preview down (they said no). True if it was online."""
    reg = registry()
    if reg.pop(f"{scan_id}|{slug}", None) is None:
        return False
    _save(reg)
    if ready():
        try:
            deploy()
        except Exception:
            pass
    return True
