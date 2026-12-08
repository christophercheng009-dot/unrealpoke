"""Gather the real facts a restaurant site is built from.

Sources, in order of trust:
  1. Google Place Details: hours, phone, address, rating, reviews, photos, services.
  2. Their current website (for redesigns): logo, brand colors, story text, menu and order links,
     social links, email, their own photos.
  3. What the scanner already knows (leads.json).

Nothing is invented: anything we can't find is listed in `todo` for the owner to supply.
"""
from __future__ import annotations

import json
import os
import re
from collections import Counter
from pathlib import Path
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup

from builder.research import best, dig, platform, search_menu

from scanner.audit import (MAP_DOMAINS, ORDER_DOMAINS, RESERVE_DOMAINS, UA, classify_url, looks_blocked,
                           normalize_url)

DETAIL_FIELDS = ",".join([
    "id", "displayName", "formattedAddress", "shortFormattedAddress", "addressComponents", "location",
    "nationalPhoneNumber", "internationalPhoneNumber", "regularOpeningHours", "rating", "userRatingCount",
    "reviews", "photos", "editorialSummary", "priceLevel", "primaryTypeDisplayName", "types", "websiteUri",
    "googleMapsUri", "takeout", "delivery", "dineIn", "reservable", "curbsidePickup", "servesBreakfast",
    "servesLunch", "servesDinner", "servesBrunch", "servesBeer", "servesWine", "servesCocktails",
    "servesCoffee", "servesDessert", "servesVegetarianFood", "outdoorSeating", "goodForChildren",
    "goodForGroups", "allowsDogs", "liveMusic", "paymentOptions", "parkingOptions", "accessibilityOptions",
])
SERVICES = [  # (Google field, label shown on the site)
    ("dineIn", "Dine-in"), ("takeout", "Takeout"), ("delivery", "Delivery"), ("curbsidePickup", "Curbside pickup"),
    ("reservable", "Reservations"), ("outdoorSeating", "Outdoor seating"), ("servesBreakfast", "Breakfast"),
    ("servesBrunch", "Brunch"), ("servesLunch", "Lunch"), ("servesDinner", "Dinner"),
    ("servesVegetarianFood", "Vegetarian options"), ("servesCoffee", "Coffee"), ("servesDessert", "Desserts"),
    ("servesBeer", "Beer"), ("servesWine", "Wine"), ("servesCocktails", "Cocktails"),
    ("goodForChildren", "Kid-friendly"), ("goodForGroups", "Good for groups"), ("allowsDogs", "Dog-friendly"),
    ("liveMusic", "Live music"),
]
SOCIAL_HOSTS = {"instagram": "instagram.com", "facebook": "facebook.com", "tiktok": "tiktok.com",
                "yelp": "yelp.com", "x": "x.com"}
MAX_IMG_BYTES = 6_000_000


def _session() -> requests.Session:
    s = requests.Session()
    s.headers.update({"User-Agent": UA, "Accept-Language": "en-US,en;q=0.9"})
    return s


# ---------------------------------------------------------------- Google
def place_details(place_id: str, cache: Path | None = None) -> dict:
    if cache and cache.exists():
        return json.loads(cache.read_text())
    key = os.environ.get("GOOGLE_PLACES_API_KEY")
    if not key or not place_id:
        return {}
    r = requests.get(f"https://places.googleapis.com/v1/places/{place_id}",
                     headers={"X-Goog-Api-Key": key, "X-Goog-FieldMask": DETAIL_FIELDS}, timeout=30)
    if r.status_code != 200:
        raise RuntimeError(f"Google Place Details error {r.status_code}: {r.text[:200]}")
    if cache:
        cache.write_text(r.text)
    return r.json()


def google_photos(details: dict, dest: Path, limit: int = 8) -> list[dict]:
    """Download up to `limit` Google photos for the preview, keeping the photographer credit
    Google requires. (Before launch, swap in the owner's own photos; see the build notes.)"""
    key = os.environ.get("GOOGLE_PLACES_API_KEY")
    out = []
    if not key:
        return out
    dest.mkdir(parents=True, exist_ok=True)
    for i, ph in enumerate((details.get("photos") or [])[:limit]):
        att = (ph.get("authorAttributions") or [{}])[0]
        f = dest / f"g{i + 1}.jpg"
        if f.exists():  # already downloaded on an earlier build: no new Google charge
            out.append({"file": f.name, "w": ph.get("widthPx"), "h": ph.get("heightPx"), "source": "google",
                        "credit": att.get("displayName", ""), "credit_url": att.get("uri", "")})
            continue
        try:
            r = requests.get(f"https://places.googleapis.com/v1/{ph['name']}/media",
                             params={"maxWidthPx": 1600, "key": key}, timeout=30)
            if r.status_code != 200 or not r.headers.get("Content-Type", "").startswith("image/"):
                continue
            f = dest / f"g{i + 1}.jpg"
            f.write_bytes(r.content)
            att = (ph.get("authorAttributions") or [{}])[0]
            out.append({"file": f.name, "w": ph.get("widthPx"), "h": ph.get("heightPx"), "source": "google",
                        "credit": att.get("displayName", ""), "credit_url": att.get("uri", "")})
        except requests.RequestException:
            continue
    return out


# ---------------------------------------------------------------- their current site
def _colors(html: str, soup: BeautifulSoup) -> list[str]:
    meta = soup.find("meta", attrs={"name": "theme-color"})
    found = []
    if meta and re.match(r"^#[0-9a-f]{6}$", (meta.get("content") or "").strip(), re.I):
        found.append(meta["content"].strip().lower())
    # Most-used saturated colors in their CSS: a decent guess at the brand color.
    counts = Counter(c.lower() for c in re.findall(r"#[0-9a-fA-F]{6}\b", html))
    for c, _ in counts.most_common(40):
        r, g, b = (int(c[i:i + 2], 16) for i in (1, 3, 5))
        mx, mn = max(r, g, b), min(r, g, b)
        if mx - mn > 60 and 50 < mx < 250:  # skip greys, near-black, near-white
            found.append(c)
    return list(dict.fromkeys(found))[:4]


BODY_FONTS = {"open sans", "roboto", "lato", "source sans pro", "source sans 3", "noto sans", "inter", "arial",
              "poppins", "nunito", "pt sans", "work sans", "raleway"}


def _fonts(html: str) -> list[dict]:
    """Google Fonts their site loads, with the weights it loads: [{"family", "weights"}], display font first."""
    out = {}
    for url in re.findall(r"fonts\.googleapis\.com/css2?\?[^\"'\s)>]+", html):
        url = url.replace("&amp;", "&")
        for spec in re.findall(r"family=([^&]+)", url):
            for fam in spec.split("|"):  # old css API joins families with |
                name, _, rest = fam.partition(":")
                name = name.replace("+", " ").strip()
                if not name or len(name) > 40:
                    continue
                ws = {int(w) for w in re.findall(r"(?<![\d.])([1-9]00)(?!\d)", rest)} or {400}
                out.setdefault(name, set()).update(ws)
    fonts = [{"family": k, "weights": sorted(v)} for k, v in out.items()]
    fonts.sort(key=lambda f: f["family"].lower() in BODY_FONTS)
    return fonts


def _about(soup: BeautifulSoup, name: str) -> str:
    """The best 'our story' paragraph on their site, if they wrote one."""
    cues = re.compile(r"\b(our story|about|family|founded|since (19|20)\d\d|tradition|recipe|chef|owner|"
                      r"grandm|hometown|passion|journey|born|grew up|mission)\b", re.I)
    best, best_score = "", 0
    for p in soup.find_all(["p", "div"]):
        if p.find(["p", "div"]):
            continue
        t = " ".join(p.get_text(" ").split())
        if not (120 <= len(t) <= 900) or "cookie" in t.lower() or "©" in t:
            continue
        s = len(cues.findall(t)) * 2 + (1 if name.split()[0].lower() in t.lower() else 0) + min(len(t), 500) / 500
        if s > best_score:
            best, best_score = t, s
    return best if best_score >= 2 else ""


def scrape_site(url: str, dest: Path) -> dict:
    """Pull reusable pieces from their current website. Returns {} if it can't be read."""
    if classify_url(url)[0] != "has_site":
        return {}
    s = _session()
    try:
        r = s.get(normalize_url(url), timeout=25)
    except requests.RequestException:
        return {}
    if r.status_code >= 400 or looks_blocked(r.status_code, r.text):
        return {}
    base, html = r.url, r.text
    soup = BeautifulSoup(html, "lxml")
    links = [(urljoin(base, a["href"]), " ".join(a.get_text(" ").split())) for a in soup.find_all("a", href=True)]
    low = lambda h: h.lower()
    out: dict = {"url": base}

    menu = [h for h, t in links if re.search(r"\bmenus?\b", t, re.I) or re.search(r"/menus?\b", low(h))]
    if menu:
        out["menu_url"] = menu[0]
        out["menu_is_pdf"] = menu[0].lower().split("?")[0].endswith(".pdf")
    order = [h for h, t in links if any(d in low(h) for d in ORDER_DOMAINS)] or \
            [h for h, t in links if re.search(r"\border\b", t, re.I) and h.startswith("http")]
    if order:
        out["order_url"] = order[0]
    reserve = [h for h, _ in links if any(d in low(h) for d in RESERVE_DOMAINS)]
    if reserve:
        out["reserve_url"] = reserve[0]
    out["socials"] = {k: next((h for h, _ in links if host in low(h)), "") for k, host in SOCIAL_HOSTS.items()}
    out["socials"] = {k: v for k, v in out["socials"].items() if v}
    mail = next((h[7:].split("?")[0] for h, _ in links if low(h).startswith("mailto:")), "")
    if not mail:
        m = re.search(r"[\w.+-]+@[\w-]+\.[\w.]{2,}", soup.get_text(" "))
        mail = m.group(0) if m and not m.group(0).lower().endswith((".png", ".jpg")) else ""
    out["email"] = mail
    cat = [h for h, t in links if re.search(r"cater", t + h, re.I)]
    if cat:
        out["catering_url"] = cat[0]
    out["about"] = _about(soup, soup.title.string if soup.title and soup.title.string else "")
    out["colors"] = _colors(html, soup)
    out["fonts"] = _fonts(html)
    desc = soup.find("meta", attrs={"name": re.compile("^description$", re.I)})
    out["description"] = (desc.get("content") or "").strip() if desc else ""

    # Their logo and their own photos (reused in the redesign, credited as theirs).
    dest.mkdir(parents=True, exist_ok=True)
    logo = soup.find("img", attrs={"src": re.compile("logo", re.I)}) or \
        soup.find("img", attrs={"alt": re.compile("logo", re.I)}) or \
        soup.find("img", attrs={"class": re.compile("logo", re.I)})
    if logo and logo.get("src"):
        f = _download(s, urljoin(base, logo["src"]), dest, "logo")
        if f:
            out["logo"] = f
    photos, seen = [], set()
    cands = [soup.find("meta", property="og:image")]
    cands = [urljoin(base, c["content"]) for c in cands if c and c.get("content")]
    for img in soup.find_all("img"):
        src = img.get("src") or img.get("data-src") or ""
        if not src or src.startswith("data:") or re.search(r"logo|icon|sprite|badge|\.svg", src, re.I):
            continue
        w = re.sub(r"\D", "", str(img.get("width") or "")) or "999"
        if int(w) >= 300:
            cands.append(urljoin(base, src))
    for u in cands:
        if u in seen or len(photos) >= 8:
            continue
        seen.add(u)
        f = _download(s, u, dest, f"site{len(photos) + 1}", min_bytes=25_000)
        if f:
            photos.append({"file": f, "source": "their site", "credit": "", "credit_url": ""})
    out["photos"] = photos
    return out


def _download(s: requests.Session, url: str, dest: Path, stem: str, min_bytes: int = 800) -> str:
    try:
        r = s.get(url, timeout=20, stream=True)
        ctype = r.headers.get("Content-Type", "")
        if r.status_code != 200 or not ctype.startswith("image/"):
            return ""
        data = r.raw.read(MAX_IMG_BYTES + 1, decode_content=True)
        if len(data) > MAX_IMG_BYTES or len(data) < min_bytes:
            return ""
        ext = {"image/png": ".png", "image/webp": ".webp", "image/svg+xml": ".svg", "image/gif": ".gif"}.get(
            ctype.split(";")[0], ".jpg")
        f = dest / f"{stem}{ext}"
        f.write_bytes(data)
        return f.name
    except (requests.RequestException, OSError):
        return ""


# ---------------------------------------------------------------- assemble
def city_of(details: dict, address: str) -> str:
    comps = details.get("addressComponents") or []
    get = lambda t: next((c.get("shortText") or c.get("longText") for c in comps if t in c.get("types", [])), "")
    city, state = get("locality") or get("sublocality") or get("neighborhood"), get("administrative_area_level_1")
    if city:
        return f"{city}, {state}" if state else city
    parts = [p.strip() for p in address.split(",")]
    return ", ".join(parts[-3:-1]) if len(parts) >= 3 else address


def gather(lead: dict, assets: Path, cache_dir: Path | None = None, extra_links: list[str] | None = None) -> dict:
    """Everything the site template needs, from Google + their current site + the scan."""
    r = lead["restaurant"]
    g = r.get("google") or {}
    pid = g.get("place_id", "")
    details = place_details(pid, (cache_dir / f"{pid}.json") if cache_dir and pid else None) if pid else {}
    site_url = lead.get("final_url") or r.get("website") or ""
    status = lead.get("site_status", "")
    current = scrape_site(site_url, assets) if status == "has_site" else {}

    # Their "website" is a Facebook/Instagram/DoorDash page: still useful as a link.
    socials = dict(current.get("socials") or {})
    order_url = current.get("order_url", "")
    if status == "social_only":
        host = classify_url(site_url)[1]
        key = next((k for k, h in SOCIAL_HOSTS.items() if h in host), "")
        if key:
            socials.setdefault(key, site_url)
    if status == "ordering_only" and site_url:
        order_url = order_url or site_url
    if (r.get("yelp") or {}).get("url"):
        socials.setdefault("yelp", r["yelp"]["url"])
    osm = r.get("osm") or {}
    for k in ("instagram", "facebook"):
        if osm.get(k) and k not in socials:
            v = osm[k]
            socials[k] = v if v.startswith("http") else f"https://www.{k}.com/{v.lstrip('@')}"

    # Dig deeper: follow every link we have to their booking, ordering, menu and social pages.
    seeds = [(u, "you added") for u in (extra_links or [])]
    seeds += [(r.get("website") or "", "Google listing"), (site_url, "Google listing"), (osm.get("website", ""), "OpenStreetMap")]
    seeds += [(v, "their site") for v in socials.values()]
    for k in ("menu_url", "order_url", "reserve_url", "catering_url"):
        if current.get(k):
            seeds.append((current[k], "their site"))
    research = dig(r["name"], seeds, site_url if status == "has_site" else "")
    fnd = research["found"]
    for kind in list(fnd):
        if kind.startswith("social:"):
            net = kind.split(":")[1]
            if net in ("instagram", "facebook", "tiktok", "yelp", "x", "youtube", "rednote"):
                socials.setdefault(net, fnd[kind][0]["url"])
    menu_url = current.get("menu_url", "") or best(fnd, "menu")
    menu_label = next((m.get("label", "") for m in fnd.get("menu", []) if m["url"] == menu_url), "")
    if not menu_url and os.environ.get("BRAVE_SEARCH_API_KEY"):
        hit = search_menu(r["name"], city_of(details, details.get("formattedAddress") or r.get("address", "")),
                          os.environ["BRAVE_SEARCH_API_KEY"])
        if hit:
            menu_url, menu_label = hit["url"], hit["label"]
            fnd.setdefault("menu", []).append({"url": hit["url"], "from": "web search", "label": hit["label"]})
        research["log"].append({"source": "Web search for a menu", "result": f"found {hit['url']}" if hit else "nothing found"})
    # Their logo: their site first, then their ordering page or link-in-bio page (it's their own brand image).
    logo = current.get("logo", "")
    for cand in ([] if logo else research.get("logos", [])):
        logo = _download(_session(), cand["url"], assets, "logo", min_bytes=1500)
        if logo:
            research["log"].append({"source": f"Logo ({cand['from']})", "result": f"found {cand['url']}"})
            break
    reserve_url = current.get("reserve_url", "") or best(fnd, "reserve")
    order_url = order_url or best(fnd, "order")
    mailto = best(fnd, "email")

    photos = list(current.get("photos") or [])
    if len(photos) < 6:
        photos += google_photos(details, assets, limit=8 - len(photos))

    hours = (details.get("regularOpeningHours") or {})
    address = details.get("formattedAddress") or r.get("address", "")
    reviews = []
    for rv in details.get("reviews") or []:
        txt = ((rv.get("originalText") or rv.get("text") or {}).get("text") or "").strip()
        if (rv.get("rating") or 0) >= 4 and 40 <= len(txt):
            reviews.append({"text": txt if len(txt) <= 320 else txt[:300].rsplit(" ", 1)[0] + "…",
                            "author": (rv.get("authorAttribution") or {}).get("displayName", "Google reviewer"),
                            "author_url": (rv.get("authorAttribution") or {}).get("uri", ""),
                            "rating": rv.get("rating"), "when": rv.get("relativePublishTimeDescription", "")})
    services = [label for f, label in SERVICES if details.get(f)]
    data = {
        "name": (details.get("displayName") or {}).get("text") or r["name"],
        "cuisine": (details.get("primaryTypeDisplayName") or {}).get("text") or r.get("cuisine") or "Restaurant",
        "types": details.get("types") or [],
        "address": address, "short_address": details.get("shortFormattedAddress") or address,
        "city": city_of(details, address),
        "lat": (details.get("location") or {}).get("latitude", r.get("lat")),
        "lng": (details.get("location") or {}).get("longitude", r.get("lng")),
        "phone": details.get("nationalPhoneNumber") or r.get("phone", ""),
        "phone_intl": details.get("internationalPhoneNumber", ""),
        "maps_url": details.get("googleMapsUri") or g.get("maps_url", ""),
        "rating": details.get("rating", g.get("rating")), "reviews_count": details.get("userRatingCount", g.get("reviews", 0)),
        "summary": ((details.get("editorialSummary") or {}).get("text") or "").strip(),
        "hours_text": hours.get("weekdayDescriptions") or g.get("hours") or [],
        "periods": hours.get("periods") or [],
        "price_level": details.get("priceLevel", ""),
        "services": services, "reviews": reviews[:3], "photos": photos,
        "about": current.get("about", ""), "description": current.get("description", ""),
        "menu_url": menu_url, "menu_label": menu_label,
        "menu_is_pdf": current.get("menu_is_pdf", False) or menu_url.lower().split("?")[0].endswith(".pdf"),
        "order_url": order_url, "reserve_url": reserve_url, "reserve_platform": platform(reserve_url) if reserve_url else "",
        "catering_url": current.get("catering_url", "") or best(fnd, "catering"),
        "email": current.get("email", "") or osm.get("email", "") or (mailto[7:].split("?")[0] if mailto else ""),
        "research": research, "reservable": bool(details.get("reservable")),
        "socials": socials, "logo": logo, "brand_colors": current.get("colors", []),
        "fonts": current.get("fonts", []),
        "old_site": site_url if status == "has_site" else "", "site_status": status,
        "from_current_site": bool(current),
    }
    todo = []
    if not data["menu_url"]:
        todo.append("Menu: get their menu (items + prices) to add a real menu section")
    elif "third party" in menu_label:
        todo.append(f"Menu: the only menu found is on {menu_label.split(' on ', 1)[-1].replace(' (third party)', '')}; "
                    "confirm with the owner it's current, or get their own")
    if not data["logo"]:
        todo.append("Logo: none found; the site uses a monogram badge in their colors. Upload their logo under "
                    "'Their logo' (from their Instagram profile, menu or sign) and rebuild: it gets featured on the site")
    if not any(p["source"] == "their site" for p in photos):
        todo.append("Photos: preview uses Google Maps photos with credit; swap in the owner's own photos before launch")
    if not data["about"]:
        todo.append("Story: ask the owner a few lines about who they are (the 'About' text is a placeholder built from facts)")
    takeaway = any(x in services for x in ("Takeout", "Delivery", "Curbside pickup"))
    if not data["order_url"] and (takeaway or not data["reserve_url"]):
        todo.append("Online ordering: ask if they use DoorDash/Toast/Square etc. to add an Order button")
    if data["reservable"] and not data["reserve_url"]:
        todo.append("Reservations: Google says they take reservations but no booking link was found "
                    "(check their Instagram bio or ask: Tock, Resy, OpenTable?)")
    if socials.get("instagram") and not extra_links:
        todo.append("Instagram: open their bio; if it links to booking, ordering or a Linktree, paste it into "
                    "'Links you found' and rebuild")
    if not data["hours_text"]:
        todo.append("Hours: not on Google; get them from the owner")
    if not data["email"]:
        todo.append("Contact email: none found; get one for the contact link and for outreach")
    data["todo"] = todo
    return data
