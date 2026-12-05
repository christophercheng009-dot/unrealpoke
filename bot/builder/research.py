"""Dig deeper into a restaurant before building: follow every link we can find to their booking, ordering,
menu and social pages.

Where we look: the website on Google, their own site (homepage plus its menu / contact / about / reservation
pages), link-in-bio pages (Linktree and similar), OpenStreetMap, and links you paste in the app.
What we don't do: log in anywhere or get around blocks. Instagram only shows a bio to logged-in visitors,
and Yelp, Tock and Facebook block automated visits, so those links are recorded and classified but not
opened; the report says what to check by hand."""
from __future__ import annotations

import re
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup

from scanner.audit import ORDER_DOMAINS, looks_blocked, normalize_url

UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36"

RESERVE = {"exploretock.com": "Tock", "resy.com": "Resy", "opentable.com": "OpenTable", "sevenrooms.com": "SevenRooms",
           "yelp.com/reservations": "Yelp Reservations", "tablecheck.com": "TableCheck", "book.squareup.com": "Square",
           "waitwhile.com": "Waitwhile", "yelp.com/waitlist": "Yelp Waitlist", "tablein.com": "Tablein"}
SOCIAL = {"instagram.com": "instagram", "facebook.com": "facebook", "fb.com": "facebook", "tiktok.com": "tiktok",
          "yelp.com/biz": "yelp", "x.com": "x", "twitter.com": "x", "youtube.com": "youtube", "xiaohongshu.com": "rednote"}
LINK_IN_BIO = ("linktr.ee", "beacons.ai", "lnk.bio", "linkin.bio", "tap.bio", "campsite.bio", "bio.link", "solo.to",
               "msha.ke", "later.com", "flowcode.com", "hoo.be", "allmylinks.com", "taplink.cc", "link.me", "linkpop.com",
               "carrd.co", "komi.io", "snipfeed.co", "stan.store", "linkbio.co", "milkshake.app")
# These need a login or block automated visits: classify the link, don't open it.
NO_FETCH = ("instagram.com", "facebook.com", "fb.com", "tiktok.com", "yelp.com", "exploretock.com", "x.com",
            "twitter.com", "xiaohongshu.com", "opentable.com", "resy.com", "doordash.com", "ubereats.com", "grubhub.com")
MENU_HOSTS = ("kwickmenu.com", "popmenu.com", "menu.app", "menufy.com", "bentobox", "spoton.com", "allmenus.com",
              "menupages.com", "mustdine.com", "sirved.com", "menuweb.menu")
PAGE_WORDS = re.compile(r"\b(menus?|contact|about|our story|reserv|book|order|catering|private|events|visit|locations?)\b", re.I)
GIFT = re.compile(r"gift.?card", re.I)


def classify(url: str, text: str = "") -> str:
    """reserve / order / menu / catering / gift / social:<name> / linkinbio / email / phone / other"""
    u = url.lower()
    if u.startswith("mailto:"):
        return "email"
    if u.startswith("tel:"):
        return "phone"
    for dom in RESERVE:
        if dom in u:
            return "reserve"
    if any(h in u for h in LINK_IN_BIO):
        return "linkinbio"
    for dom, name in SOCIAL.items():
        if dom in u and "/reservations" not in u:
            return f"social:{name}"
    if any(d in u for d in ORDER_DOMAINS):
        return "order"
    if any(h in u for h in MENU_HOSTS) or re.search(r"/menus?\b|menu\.pdf|\bmenu\b", u) or re.search(r"\bmenus?\b", text, re.I):
        return "menu"
    if re.search(r"catering|private.?(event|dining|party)", u + " " + text, re.I):
        return "catering"
    if GIFT.search(u + " " + text):
        return "gift"
    if re.search(r"\b(reserv|book a table|book now)\b", text, re.I):
        return "reserve"
    if re.search(r"\b(order (online|now|pickup|delivery)|order here)\b", text, re.I):
        return "order"
    return "other"


def platform(url: str) -> str:
    u = url.lower()
    return next((name for dom, name in RESERVE.items() if dom in u), "") or \
        next((d.split(".")[0].title() for d in ORDER_DOMAINS if d in u), "")


def _host(u: str) -> str:
    return urlparse(u).netloc.lower().removeprefix("www.")


def _get(s: requests.Session, url: str):
    try:
        r = s.get(normalize_url(url), timeout=20)
    except requests.RequestException as e:
        return None, f"couldn't connect ({type(e).__name__})"
    if looks_blocked(r.status_code, r.text):
        return None, f"blocks automated visits (HTTP {r.status_code}); check by hand"
    if r.status_code >= 400:
        return None, f"HTTP {r.status_code}"
    return r, ""


def _links(r) -> list[tuple[str, str]]:
    soup = BeautifulSoup(r.text, "lxml")
    return [(urljoin(r.url, a["href"]).split("#")[0], " ".join(a.get_text(" ").split())[:80])
            for a in soup.find_all("a", href=True)]


def dig(name: str, seeds: list[tuple[str, str]], site_url: str = "", max_pages: int = 6) -> dict:
    """seeds: [(url, where it came from)]. Returns {"found": {kind: [{url, from, label}]}, "log": [{source, result}]}"""
    s = requests.Session()
    s.headers.update({"User-Agent": UA, "Accept-Language": "en-US,en;q=0.9"})
    found: dict[str, list[dict]] = {}
    log: list[dict] = []
    seen: set[str] = set()

    def add(url: str, where: str, text: str = ""):
        url = url.strip()
        if not url or url in seen or url.startswith(("javascript:", "#")):
            return
        seen.add(url)
        kind = classify(url, text)
        if kind == "other":
            return
        found.setdefault(kind, []).append({"url": url, "from": where, "label": platform(url) or text})

    queue: list[tuple[str, str]] = []
    norm = lambda u: re.sub(r"^https?://(www\.)?", "", u.strip().lower()).split("?")[0].rstrip("/")
    uniq, done_seeds = [], set()
    for url, where in seeds:
        if url and norm(url) not in done_seeds:
            done_seeds.add(norm(url))
            uniq.append((url, where))
    user_added = any(w == "you added" for _, w in uniq)
    for url, where in uniq:
        add(url, where)
        kind = classify(url)
        if kind == "linkinbio" or (kind == "other" and not any(h in url.lower() for h in NO_FETCH)):
            queue.append((url, where))
        elif kind.startswith("social:instagram"):
            log.append({"source": f"Instagram ({where})", "result": "Bio and its link are only shown to logged-in visitors"
                        + ("; you added links by hand." if user_added else
                           ". Open it and paste the bio link (booking, ordering, Linktree) into Links you found.")})
        elif kind.startswith("social:"):
            log.append({"source": f"{kind.split(':')[1].title()} ({where})", "result": "link recorded; this site blocks automated visits"})
        elif kind in ("reserve", "order", "menu"):
            log.append({"source": f"{platform(url) or kind.title()} ({where})", "result": f"{kind} link: {url}"})

    site_host = _host(site_url) if site_url else ""
    pages = 0
    visited: set[str] = set()
    while queue and pages < max_pages:
        url, where = queue.pop(0)
        if norm(url) in visited:
            continue
        visited.add(norm(url))
        r, err = _get(s, url)
        pages += 1
        label = "Link-in-bio page" if classify(url) == "linkinbio" else ("Their site" if _host(url) == site_host else "Page")
        if not r:
            log.append({"source": f"{label}: {url}", "result": err})
            continue
        before = {k: len(v) for k, v in found.items()}
        links = _links(r)
        for h, t in links:
            add(h, f"{label.lower()} {_host(url)}", t)
            # Follow their own site's useful pages and any link-in-bio page we come across.
            if (site_host and _host(h) == site_host and PAGE_WORDS.search(h + " " + t)
                    and h.rstrip("/") != url.rstrip("/") and h not in {q for q, _ in queue} and pages + len(queue) < max_pages):
                queue.append((h, "their site"))
            elif classify(h) == "linkinbio" and h not in {q for q, _ in queue}:
                queue.append((h, f"linked from {_host(url)}"))
        new = {k: len(v) - before.get(k, 0) for k, v in found.items() if len(v) > before.get(k, 0)}
        log.append({"source": f"{label}: {url}",
                    "result": ("found " + ", ".join(f"{n} {k.replace('social:', '')}" for k, n in new.items())) if new else "nothing new"})
    return {"found": found, "log": log}


def best(found: dict, kind: str) -> str:
    items = found.get(kind) or []
    if kind == "reserve":  # a real booking platform beats a 'reservations' page
        items = sorted(items, key=lambda x: not platform(x["url"]))
    return items[0]["url"] if items else ""
