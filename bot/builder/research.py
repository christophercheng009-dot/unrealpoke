"""Dig deeper into a restaurant before building: follow every link we can find to their booking, ordering,
menu and social pages.

Where we look: the website on Google, their own site (homepage plus its menu / contact / about / reservation
pages, footer links, embedded menu widgets, menu PDFs and common menu paths like /menu), their online-ordering page
(Square, Toast, ChowNow, MealKeyway...: it shows the full menu, and often their logo), link-in-bio pages (Linktree
and similar), OpenStreetMap, links you paste in the app, and with a Brave key a web search for a menu page.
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
# Ordering platforms whose page lists the full menu with prices and can be opened without a login.
MENU_PLATFORMS = ("square.site", "squareup.com/store", "toasttab.com", "toast.site", "chownow.com", "clover.com/online",
                  "cloveronline.com", "mealkeyway.com", "menufy.com", "beyondmenu.com", "popmenu.com", "bentobox",
                  "spoton.com", "gloriafood.com", "foodbooking.com", "order.online", "orderonlinemenu.com", "skytab.com",
                  "kwickmenu.com", "smartonlineorder.com", "ordering.app", "hungerrush.com", "orderspoon.com",
                  "slicelife.com", "owner.com", "menu.app")
# Third-party menu sites: shown only as a fallback, and flagged so the owner confirms the menu is current.
THIRD_PARTY_MENUS = ("allmenus.com", "menupages.com", "sirved.com", "menuweb.menu", "mustdine.com", "zmenu.com",
                     "menuism.com", "places.singleplatform.com", "chinesemenuonline.com")
PAGE_WORDS = re.compile(r"\b(menus?|contact|about|our story|reserv|book|order|catering|private|events|visit|locations?|"
                        r"food|dinner|lunch|brunch|breakfast|drinks?|wine|happy.?hour|eat)\b", re.I)
MENU_WORDS = re.compile(r"\b(menus?|our food|food|dinner|lunch|brunch|breakfast|drinks?|wine list|happy.?hour|desserts?|"
                        r"carta|la carte)\b", re.I)
PRICE = re.compile(r"(?<![\w$])\$\s?\d{1,3}(?:\.\d{2})?(?!\d)")
MENU_PATHS = ("/menu", "/menus", "/our-menu", "/food-menu", "/food", "/menu.html", "/menu.pdf")
PLATFORM_WORDS = re.compile(r"square|toast|chownow|clover|mealkeyway|menufy|popmenu|bentobox|spoton|gloria|linktree|"
                            r"beacons|skytab|doordash|grubhub|ubereats|powered|google|apple|android|visa|mastercard", re.I)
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
    if any(d in u for d in ORDER_DOMAINS) or any(d in u for d in MENU_PLATFORMS):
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


def is_menu_platform(url: str) -> bool:
    return any(d in url.lower() for d in MENU_PLATFORMS)


def logo_candidates(r) -> list[str]:
    """Logo images a page declares: schema.org/JSON "logo", then <img> or element marked as a logo.
    Skips images of the platform itself (Square, Linktree, payment badges...)."""
    html, out = r.text, []
    for m in re.finditer(r'"logo"\s*:\s*(?:\{[^{}]*?"url"\s*:\s*)?"([^"]{5,400})"', html):
        out.append(m.group(1).replace("\\/", "/"))
    soup = BeautifulSoup(html, "lxml")
    for el in soup.find_all(["img", "div", "a", "span"], limit=4000):
        attrs = " ".join(str(el.get(k) or "") for k in ("src", "alt", "class", "id"))
        if not re.search(r"logo", attrs, re.I):
            continue
        img = el if el.name == "img" else el.find("img")
        if img and img.get("src") and not PLATFORM_WORDS.search(" ".join(str(img.get(k) or "") for k in ("src", "alt"))):
            out.append(img["src"])
    good = []
    for u in out:
        if u.startswith("data:") or PLATFORM_WORDS.search(u.split("?")[0].rsplit("/", 1)[-1]):
            continue
        good.append(urljoin(r.url, u))
    return list(dict.fromkeys(good))


def menu_on_page(r) -> str:
    """Why this page is itself a menu (many prices, an embedded menu widget, a menu in its schema), or ''."""
    text = BeautifulSoup(r.text, "lxml").get_text(" ")
    prices = len(PRICE.findall(text))
    if prices >= 8:
        return f"{prices} prices listed"
    if re.search(r'"hasMenu"|"@type"\s*:\s*"Menu"', r.text):
        return "menu in the page's data"
    for m in re.finditer(r'<(?:iframe|embed|object|script)[^>]+(?:src|data)="([^"]+)"', r.text, re.I):
        if any(h in m.group(1).lower() for h in MENU_HOSTS + MENU_PLATFORMS) and "menu" in m.group(1).lower():
            return "embedded menu"
    return ""


def search_menu(name: str, city: str, key: str) -> dict:
    """Brave web search for a menu page when we found none. Returns {"url", "label", "third_party"} or {}.
    Results are matched on the restaurant's name; nothing is opened (menu sites may block automated visits)."""
    from scanner.findsite import brave_search, core_name
    core = core_name(name)
    words = [w for w in core.split() if len(w) > 2] or core.split()
    town = (city or "").split(",")[0].strip().lower()
    if not words:
        return {}
    for x in brave_search(f'"{core}" {town} menu', key):
        u, t = x["url"].lower(), x["title"].lower()
        hay = t + " " + u.replace("-", " ")
        if not all(w in hay for w in words):
            continue
        if any(h in u for h in THIRD_PARTY_MENUS) and (not town or town in hay):
            return {"url": x["url"], "label": f"Menu on {_host(x['url'])} (third party)", "third_party": True}
        if is_menu_platform(u):
            return {"url": x["url"], "label": "Menu on their ordering page", "third_party": False}
    return {}


def dig(name: str, seeds: list[tuple[str, str]], site_url: str = "", max_pages: int = 10) -> dict:
    """seeds: [(url, where it came from)].
    Returns {"found": {kind: [{url, from, label}]}, "log": [{source, result}], "logos": [{url, from}]}"""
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
        if kind == "other" and url.lower().split("?")[0].endswith(".pdf") and MENU_WORDS.search(url + " " + text):
            kind = "menu"   # dinner.pdf, "Drinks" -> a PDF menu
        if kind == "other" and re.fullmatch(r"(?:our |view |see |the )?(?:food|dinner|lunch|brunch|breakfast|drinks?|"
                                            r"wine list|happy hour|desserts?)(?: menus?)?", text.strip(), re.I):
            kind = "menu"   # a link called "Dinner" or "Drinks"
        if kind == "other":
            return
        found.setdefault(kind, []).append({"url": url, "from": where, "label": platform(url) or text})
        if kind == "order" and is_menu_platform(url):   # their ordering page lists the whole menu
            found.setdefault("menu", []).append({"url": url, "from": where,
                                                 "label": f"Menu on their ordering page ({platform(url) or _host(url)})"})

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
        if kind == "linkinbio" or (kind in ("other", "order", "menu") and not any(h in url.lower() for h in NO_FETCH)
                                   and (kind == "other" or is_menu_platform(url))):
            queue.append((url, where))
        elif kind.startswith("social:instagram"):
            log.append({"source": f"Instagram ({where})", "result": "Bio and its link are only shown to logged-in visitors"
                        + ("; you added links by hand." if user_added else
                           ". Open it and paste the bio link (booking, ordering, Linktree) into Links you found.")})
        elif kind.startswith("social:"):
            log.append({"source": f"{kind.split(':')[1].title()} ({where})", "result": "link recorded; this site blocks automated visits"})
        if kind in ("reserve", "order", "menu"):
            log.append({"source": f"{platform(url) or kind.title()} ({where})", "result": f"{kind} link: {url}"})

    site_host = _host(site_url) if site_url else ""
    logos: list[dict] = []
    guessed: set[str] = set()
    pages = 0
    visited: set[str] = set()
    while queue and pages < max_pages + (len(guessed) if guessed else 0):
        url, where = queue.pop(0)
        if norm(url) in visited:
            continue
        visited.add(norm(url))
        r, err = _get(s, url)
        pages += 1
        label = "Link-in-bio page" if classify(url) == "linkinbio" else ("Their site" if _host(url) == site_host else "Page")
        if not r:
            if url not in guessed:
                log.append({"source": f"{label}: {url}", "result": err})
            continue
        if url in guessed:
            why = menu_on_page(r)
            title = (BeautifulSoup(r.text, "lxml").title or "")
            title = title.get_text(" ") if title else ""
            if why or (r.url.rstrip("/") == url.rstrip("/") and re.search(r"\bmenus?\b", title, re.I)):
                found.setdefault("menu", []).append({"url": r.url, "from": "their site (common menu address)",
                                                     "label": f"Menu ({why or 'menu page'})"})
                log.append({"source": f"Their site: {url}", "result": "found their menu page"})
                queue = [q for q in queue if q[0] not in guessed]
            continue
        before = {k: len(v) for k, v in found.items()}
        own = bool(site_host) and _host(r.url) == site_host
        if own or label == "Link-in-bio page" or is_menu_platform(r.url):
            for lg in logo_candidates(r)[:2]:
                logos.append({"url": lg, "from": label.lower() + " " + _host(r.url)})
        why = menu_on_page(r) if (own or classify(url) == "menu") else ""
        if why and not is_menu_platform(r.url):
            found.setdefault("menu", []).append({"url": r.url, "from": f"{label.lower()} {_host(url)}", "label": f"Menu ({why})"})
        links = _links(r)
        # menu widgets and PDFs are often in iframes or embeds rather than links
        links += [(urljoin(r.url, m.group(1)), "menu") for m in
                  re.finditer(r'<(?:iframe|embed|object)[^>]+(?:src|data)="([^"]+)"', r.text, re.I)
                  if "menu" in m.group(1).lower()]
        for h, t in links:
            add(h, f"{label.lower()} {_host(url)}", t)
            # Follow their own site's useful pages and any link-in-bio page we come across.
            if (site_host and _host(h) == site_host and PAGE_WORDS.search(h + " " + t)
                    and h.rstrip("/") != url.rstrip("/") and h not in {q for q, _ in queue} and pages + len(queue) < max_pages):
                queue.append((h, "their site"))
            elif classify(h) == "linkinbio" and h not in {q for q, _ in queue}:
                queue.append((h, f"linked from {_host(url)}"))
        if own and not found.get("menu") and not queue and not guessed:
            # nothing linked as a menu: try the usual menu addresses on their own site
            guessed.update(urljoin(r.url, p) for p in MENU_PATHS)
            for g in sorted(guessed):
                queue.append((g, "their site (common menu address)"))
        new = {k: len(v) - before.get(k, 0) for k, v in found.items() if len(v) > before.get(k, 0)}
        log.append({"source": f"{label}: {url}",
                    "result": ("found " + ", ".join(f"{n} {k.replace('social:', '')}" for k, n in new.items())) if new else "nothing new"})
    return {"found": found, "log": log, "logos": logos}


def best(found: dict, kind: str) -> str:
    items = found.get(kind) or []
    if kind == "reserve":  # a real booking platform beats a 'reservations' page
        items = sorted(items, key=lambda x: not platform(x["url"]))
    if kind == "menu":  # their own menu page beats the menu on their ordering page
        items = sorted(items, key=lambda x: "ordering page" in (x.get("label") or ""))
    return items[0]["url"] if items else ""
