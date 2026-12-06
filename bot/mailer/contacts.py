"""Find who to email: the restaurant's (ideally the owner's) email address, so outreach doesn't stall on "no address".

Runs on every build (when their site gave no email) and every draft, and from the "Find their email" button.
Where it looks, most trusted first:
  1. what the build already found (their site, OpenStreetMap, mailto links)
  2. their own site: home, contact and about pages
  3. link-in-bio pages (Linktree etc.) and their ordering page, when we found them
  4. a Brave web search ("<name> <town> email" / "contact"), using the result snippets and opening the top
     results that show their name plus their phone or street address
Instagram, Facebook, Yelp, Tock and other login/bot-walled sites are never opened (rule in CLAUDE.md); their
search-result snippets can still be read.

When nothing turns up, the result says so and gives the phone number (and contact form / Instagram, if any) so the
owner knows to call or DM instead."""
from __future__ import annotations

import os
import re
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup

from builder.research import LINK_IN_BIO, NO_FETCH, UA
from scanner.findsite import brave_search, core_name, directory_text, is_directory, matches

EMAIL_RX = re.compile(r"(?<![\w.+-])[A-Za-z0-9][\w.+-]{0,63}@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,24}(?![\w-])")
OBFUSCATED_RX = re.compile(r"([A-Za-z0-9][\w.+-]{0,63})\s*[\[(]\s*at\s*[\])]\s*([A-Za-z0-9-]+(?:\s*[\[(]\s*dot\s*[\])]\s*[A-Za-z0-9-]+)+)", re.I)
DOT_RX = re.compile(r"\s*[\[(]\s*dot\s*[\])]\s*", re.I)
# Addresses that belong to a platform, a template or nobody, never the restaurant.
JUNK_DOMAINS = ("example.", "sentry", "wixpress.com", "wix.com", "squarespace.com", "godaddy.com", "domain.com",
                "email.com", "yourdomain", "mysite.com", "sitename", "toasttab.com", "squareup.com", "square.site",
                "doordash.com", "ubereats.com", "grubhub.com", "yelp.com", "google.com", "facebook.com", "instagram.com",
                "chownow.com", "clover.com", "mealkeyway.com", "popmenu.com", "bentobox", "spoton.com", "linktr.ee",
                "restaurantji.com", "restaurantguru.com", "allmenus.com", "menupages.com", "tripadvisor.", "opentable.com",
                "resy.com", "exploretock.com", "sentry.io", "cloudflare", "schema.org", "w3.org", "apple.com", "beyondmenu.com",
                "gloriafood.com", "menufy.com", "seamless.com", "postmates.com", "hey-restaurants.com", "restaurants-us.com")
JUNK_LOCAL = re.compile(r"^(no-?reply|do-?not-?reply|privacy|abuse|postmaster|webmaster|support|noreply|mailer-daemon|"
                        r"press|legal|dmca|unsubscribe|bounce|careers|jobs|hr|accessibility|ads|advertising|"
                        r"user|name|email|your-?email|you|test|admin)$", re.I)
FREE_MAIL = ("gmail.com", "yahoo.com", "hotmail.com", "outlook.com", "icloud.com", "aol.com", "live.com", "me.com",
             "msn.com", "ymail.com", "qq.com", "163.com", "comcast.net", "att.net", "sbcglobal.net", "proton.me", "protonmail.com")
GENERIC_LOCAL = ("info", "hello", "contact", "hi", "team", "office", "events", "catering", "orders", "order", "reservations",
                 "booking", "bookings", "general", "inquiries", "inquiry", "eat", "food", "manager", "marketing")
CONTACT_PATHS = ("contact", "contact-us", "about", "about-us", "catering", "events", "private-events")
CONFIDENCE = {"high": 3, "good": 2, "check": 1}


def _session() -> requests.Session:
    s = requests.Session()
    s.headers.update({"User-Agent": UA, "Accept-Language": "en-US,en;q=0.9"})
    return s


def _host(u: str) -> str:
    return urlparse(u).netloc.lower().removeprefix("www.")


def _fetchable(u: str) -> bool:
    return u.startswith("http") and not any(h in u.lower() for h in NO_FETCH)


def _page(s: requests.Session, url: str) -> tuple[str, str, BeautifulSoup | None]:
    """(final url, visible text + mailto links, soup)"""
    try:
        r = s.get(url, timeout=8, allow_redirects=True)
    except requests.RequestException:
        return "", "", None
    if r.status_code in (401, 403, 429, 503):
        return "BLOCKED", "", None   # a bot wall: don't try to get around it (CLAUDE.md), the owner checks by hand
    if r.status_code >= 400 or "text/html" not in r.headers.get("Content-Type", ""):
        return "", "", None
    soup = BeautifulSoup(r.text[:800_000], "lxml")
    mailtos = " ".join(a["href"][7:].split("?")[0] for a in soup.find_all("a", href=True) if a["href"].lower().startswith("mailto:"))
    for t in soup(["script", "style", "noscript"]):
        t.decompose()
    return r.url, " ".join(soup.get_text(" ").split()) + " " + mailtos, soup


def emails_in(text: str) -> list[str]:
    out = [m.group(0) for m in EMAIL_RX.finditer(text or "")]
    for m in OBFUSCATED_RX.finditer(text or ""):   # name [at] place [dot] com
        out.append(m.group(1) + "@" + DOT_RX.sub(".", m.group(2)))
    seen, keep = set(), []
    for e in out:
        e = e.strip(".").lower()
        local, _, dom = e.partition("@")
        if e in seen or not dom or dom.endswith((".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".js", ".css")):
            continue
        if any(j in dom for j in JUNK_DOMAINS) or JUNK_LOCAL.match(local) or re.fullmatch(r"[0-9a-f]{16,}", local):
            continue
        seen.add(e)
        keep.append(e)
    return keep


def _related(email: str, name: str, own_host: str) -> bool:
    """Does this address plausibly belong to the restaurant? At their domain, or with their name in it."""
    local, _, dom = email.partition("@")
    if own_host and (dom == own_host or dom.endswith("." + own_host)):
        return True
    words = [w for w in re.sub(r"[^a-z0-9 ]", " ", core_name(name).lower()).split() if len(w) > 2]
    blob = (local + dom).replace(".", "").replace("-", "")
    return any(w in blob for w in words)


def _rank(c: dict) -> tuple:
    local = c["email"].split("@")[0]
    personal = not any(local.startswith(g) for g in GENERIC_LOCAL)
    return (CONFIDENCE[c["confidence"]], c.get("own_domain", False), personal and c.get("owner_hint", False), personal)


def find_contact(b: dict, use_search: bool = True) -> dict:
    """b is build.json. Returns {"email", "source", "confidence", "others", "phone", "contact_form", "instagram",
    "note", "checked"}; email is "" when none was found (note then says to call, use the form or DM)."""
    f, old = b.get("facts") or {}, b.get("old") or {}
    name, phone, address = b.get("name", ""), f.get("phone", ""), f.get("address", "")
    town = (f.get("city") or "").split(",")[0].strip()
    own = old.get("url", "") if old.get("status") == "has_site" else ""
    own_host = _host(own) if own else ""
    found: dict[str, dict] = {}
    checked: list[str] = []
    by_hand: list[str] = []
    form = ""

    def add(email: str, source: str, confidence: str, owner_hint: bool = False):
        own_dom = bool(own_host) and email.split("@")[1].endswith(own_host)
        if own_dom:
            confidence = "high"
        c = found.get(email)
        new = {"email": email, "source": source, "confidence": confidence, "own_domain": own_dom, "owner_hint": owner_hint}
        if not c or _rank(new) > _rank(c):
            found[email] = new

    # 1) what the build already found
    if f.get("email"):
        add(f["email"].lower(), f.get("email_source") or "their website", f.get("email_confidence") or "high")

    s = _session()

    def scan_page(url: str, label: str, must_match: bool):
        nonlocal form
        final, text, soup = _page(s, url)
        if final == "BLOCKED" and label.startswith("their website"):
            by_hand.append(_host(url))
        if not text or (not label.startswith("their website") and directory_text(text)):
            return
        why = matches(text, name, phone, address, _host(final or url))
        if must_match and not why:
            return
        if label.startswith("their website") and soup is not None and not form and soup.find("form") and soup.find(["textarea"]) and \
                re.search(r"contact|message|inquir|get in touch", text, re.I):
            form = final or url
        low = text.lower()
        page_host = _host(final or url)
        for e in emails_in(text):
            dom = e.split("@")[1]
            if page_host and page_host != own_host and (dom == page_host or page_host.endswith("." + dom)) \
                    and not _related(e, name, own_host):
                continue   # a listing site's own address (hello@listing-site.com), not the restaurant's
            at = low.find(e)
            near = low[max(0, at - 160): at + 60] if at >= 0 else ""
            owner = bool(re.search(r"\bowner|chef|founder|proprietor|general manager\b", near))
            conf = "good" if why or _related(e, name, own_host) else "check"
            add(e, label, conf, owner)

    # 2) their own site: home + contact/about pages
    if own and _fetchable(own):
        base = own if own.endswith("/") else own + "/"
        checked.append(f"their site ({own_host})")
        scan_page(own, f"their website ({own_host})", False)
        for p in CONTACT_PATHS:
            if any(x["confidence"] == "high" for x in found.values()) and form:
                break
            scan_page(urljoin(base, p), f"their website ({own_host}/{p})", False)

    # 3) link-in-bio and ordering pages we found while building
    rf = (b.get("research") or {}).get("found") or {}
    extra = [x["url"] for k in ("linkinbio", "order") for x in rf.get(k, [])]
    extra += [u for u in (f.get("socials") or {}).values() if any(h in u for h in LINK_IN_BIO)]
    for u in list(dict.fromkeys(extra))[:4]:
        if _fetchable(u):
            checked.append(_host(u))
            scan_page(u, f"their {_host(u)} page", True)

    # 4) web search
    key = os.environ.get("BRAVE_SEARCH_API_KEY", "")
    if use_search and key and not any(x["confidence"] in ("high", "good") for x in found.values()):
        core = core_name(name)
        plain = re.sub(r"\s+", " ", re.sub(r"[^\x00-\x7f]+", " ", name)).strip(" .,-") or core
        words = [w for w in core.lower().split() if len(w) > 2]
        opened, seen_sites = 0, set()
        # the last two read what the search engine shows of their Instagram / Yelp pages (bios often list an email);
        # those sites themselves are never opened
        for q in (f"{plain} {town} email", f"{plain} {town} contact", f"site:instagram.com {plain} {town}",
                  f"site:yelp.com {plain} {town}"):
            checked.append(f"web search: {q}")
            for x in brave_search(q, key):
                u = x.get("url", "")
                h = _host(u)
                # their own site that the scan missed (e.g. mizuritea.com): read its contact pages too
                if not own and _fetchable(u) and h not in seen_sites and words and any(w in h.replace("-", "") for w in words) \
                        and not any(d in h for d in JUNK_DOMAINS) and not is_directory(u):
                    seen_sites.add(h)
                    base = f"https://{urlparse(u).netloc}/"
                    final, text, _ = _page(s, base)
                    if final == "BLOCKED":
                        by_hand.append(h)
                    elif text and not directory_text(text) and matches(text, name, phone, address, h):
                        checked.append(f"their site ({h})")
                        for pth in ("",) + CONTACT_PATHS[:4]:
                            scan_page(urljoin(base, pth), f"their website ({h}{'/' + pth if pth else ''})", False)
                snippet = " ".join([x.get("title", ""), x.get("description", "")] + list(x.get("extra_snippets") or []))
                snippet = re.sub(r"<[^>]+>", "", snippet)
                for e in emails_in(snippet):
                    if _related(e, name, own_host) or core.lower() in snippet.lower():
                        add(e, f"web search result ({_host(u)})", "good" if _related(e, name, own_host) else "check")
                if opened < 4 and _fetchable(u) and not any(_host(u) == _host(v) for v in [own] if v):
                    opened += 1
                    scan_page(u, f"{_host(u)} (shows their name and phone/address)", True)
            if any(x["confidence"] in ("high", "good") for x in found.values()):
                break

    best = sorted(found.values(), key=_rank, reverse=True)
    top = best[0] if best else None
    insta = (f.get("socials") or {}).get("instagram", "")
    if top:
        note = "" if top["confidence"] != "check" else \
            f"Found {top['email']} on {top['source']}, but it isn't clearly theirs: double-check before sending."
    else:
        ways = [f"call {phone}" if phone else "", f"use their contact form ({form})" if form else "",
                "DM them on Instagram" if insta else ""] + \
               [f"check {h} by hand (it may be theirs; it blocks automated visits)" for h in dict.fromkeys(by_hand)]
        ways = [w for w in ways if w]
        where = (["their site"] if any(c.startswith("their site") for c in checked) else []) + \
                (["their link pages"] if any(not c.startswith(("their site", "web search")) for c in checked) else []) + \
                (["the web, Instagram and Yelp search results"] if any(c.startswith("web search") for c in checked) else [])
        note = "No email found" + (f" (searched {', '.join(where)})" if where else "") + \
               (". Only a phone number: " if phone and len(ways) == 1 else ". Instead: ") + (", or ".join(ways) or "ask in person") + "."
    if top:
        marker = "Email to double-check" if top["confidence"] == "check" else ""
    elif phone and not form and not insta and not by_hand:
        marker = "No email: phone only"
    else:
        marker = "No email: " + " or ".join(w for w, ok in (("call", phone), ("contact form", form), ("DM", insta),
                                                            ("check their site", by_hand)) if ok)
        marker = marker if not marker.endswith(": ") else "No email found"
    return {"email": top["email"] if top else "", "source": top["source"] if top else "", "marker": marker,
            "confidence": top["confidence"] if top else "", "others": [x["email"] for x in best[1:4]],
            "phone": phone, "contact_form": form, "instagram": insta, "note": note, "checked": checked,
            "check_by_hand": list(dict.fromkeys(by_hand))}


NO_EMAIL_TODO = "Contact email: none found"


def apply_contact(b: dict, use_search: bool = True) -> dict:
    """Find the contact for build.json `b` and record it there: b["contact"], facts.email (+ source/confidence)
    and the to-do line. Never raises: a failed lookup just says so."""
    try:
        c = find_contact(b, use_search=use_search)
    except Exception as e:   # network trouble etc.; the build/draft must still finish
        c = {"email": "", "note": f"Couldn't look for an email ({type(e).__name__})", "phone": (b.get("facts") or {}).get("phone", "")}
    f = b.setdefault("facts", {})
    if c.get("email") and not f.get("email"):
        f.update(email=c["email"], email_source=c["source"], email_confidence=c["confidence"])
    b["contact"] = c
    todo = [t for t in b.get("todo") or [] if not t.startswith((NO_EMAIL_TODO, "Contact email"))]
    if c.get("email"):
        if c.get("confidence") == "check":
            todo.append(f"Contact email: {c['email']} from {c['source']}; not clearly theirs, double-check it")
    else:
        todo.append(f"{NO_EMAIL_TODO} for outreach. {c.get('note', '')}".strip())
    b["todo"] = todo
    return c
