"""Build a one-page website for a lead from a scan, then grade it with the scanner.

    from builder.build import build_site
    result = build_site("arcadia-ca-20261204", lead_key, emit=print)

Output: reports/<scan>/sites/<slug>/
    index.html, images/, shots/ (phone/desktop screenshots), build.json (facts, changes, to-dos, scores)
"""
from __future__ import annotations

import datetime as dt
import functools
import hashlib
import json
import re
import shutil
import threading
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape

from scanner.audit import audit, score
from scanner.models import Audit, CheckResult, Restaurant, MANUAL
from scanner.pipeline import REPORTS, load_env, slugify
from scanner.audit import classify_url
from scanner.render import Renderer
from builder import palette, reports
from scanner.chains import lead_franchise_reason

from . import changes as ch
from . import wording as wd
from .collect import gather
from .theme import pick

TEMPLATES = Path(__file__).parent / "templates"
DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
G_DAY = {0: "Sunday", 1: "Monday", 2: "Tuesday", 3: "Wednesday", 4: "Thursday", 5: "Friday", 6: "Saturday"}
ICONS = {
    "call": '<svg viewBox="0 0 24 24"><path d="M22 16.9v3a2 2 0 0 1-2.2 2 19.8 19.8 0 0 1-8.6-3.1 19.5 19.5 0 0 1-6-6A19.8 19.8 0 0 1 2.1 4.2 2 2 0 0 1 4.1 2h3a2 2 0 0 1 2 1.7c.1.9.4 1.8.7 2.7a2 2 0 0 1-.5 2.1L8 9.8a16 16 0 0 0 6 6l1.3-1.3a2 2 0 0 1 2.1-.4c.9.3 1.8.6 2.7.7a2 2 0 0 1 1.7 2z"/></svg>',
    "map": '<svg viewBox="0 0 24 24"><path d="M21 10c0 7-9 13-9 13S3 17 3 10a9 9 0 0 1 18 0z"/><circle cx="12" cy="10" r="3"/></svg>',
    "order": '<svg viewBox="0 0 24 24"><path d="M6 2 3 6v14a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2V6l-3-4z"/><path d="M3 6h18M16 10a4 4 0 0 1-8 0"/></svg>',
    "menu": '<svg viewBox="0 0 24 24"><path d="M4 6h16M4 12h16M4 18h10"/></svg>',
    "dine": '<svg viewBox="0 0 24 24"><path d="M3 2v7a3 3 0 0 0 3 3v10M9 2v7a3 3 0 0 1-3 3M6 2v5M18 22V2c-2.5 1-4 3.5-4 7v4h4"/></svg>',
    "bag": '<svg viewBox="0 0 24 24"><path d="M6 7h12l1 14H5z"/><path d="M9 7a3 3 0 0 1 6 0"/></svg>',
    "car": '<svg viewBox="0 0 24 24"><path d="M3 13l2-6h14l2 6v5h-3M6 18H3v-5h18"/><circle cx="7.5" cy="17.5" r="1.5"/><circle cx="16.5" cy="17.5" r="1.5"/></svg>',
}

LAYOUTS = ("bold", "editorial", "cozy", "market")
LAYOUT_INFO = {
    "bold": "Bold: full photo hero, scrolling ticker, chunky cards",
    "editorial": "Editorial: quiet and refined, split hero, serif type, hairline rules",
    "cozy": "Cozy: soft and rounded, photo collage, speech-bubble reviews",
    "market": "Market: menu-first, photo mosaic, order-focused, menu-board hours",
}


def monogram(name: str) -> str:
    """The letter for the badge and tab icon: first letter of the first Latin word ('炭火焼鳥 Kidori' -> 'K'), else the first character."""
    m = re.search(r"[A-Za-z0-9]", name)
    return (m.group(0) if m else name[:1]).upper()


def choose_layout(data: dict, override: str = "") -> tuple[str, str]:
    """(layout, why). The look follows what kind of place it is; you can override it per lead in the app."""
    if override in LAYOUTS:
        return override, "picked by you"
    blob = " ".join([data.get("cuisine", ""), data.get("name", ""), " ".join(data.get("types") or [])]).lower().replace("_", " ")
    price = str(data.get("price_level") or "")
    svc = data.get("services") or []
    if re.search(r"cafe|coffee|bakery|bakehouse|pastry|patisserie|donut|dessert|boba|bubble tea|tea house|tea shop|crepe|"
                 r"ice cream|gelato|cookie|bagel|brunch|breakfast|juice|smoothie|cake|waffle|creamery|shaved ice", blob):
        return "cozy", "cafe / bakery / dessert"
    if re.search(r"\bbar\b|pub|tavern|lounge|karaoke|brew|sports|night ?club", blob) and not re.search(r"wine bar|sushi bar|omakase", blob):
        return "bold", "bar / lounge"
    if (re.search(r"omakase|yakitori|kaiseki|fine dining|wine bar|steak ?house|french|tasting|izakaya|sushi bar|"
                  r"chef|bistro|trattoria|oyster", blob)
            or price in ("PRICE_LEVEL_EXPENSIVE", "PRICE_LEVEL_VERY_EXPENSIVE")
            or (data.get("reserve_url") and "Takeout" not in svc)):
        return "editorial", "reservation-led / upscale"
    if re.search(r"\bbar\b|pub|tavern|lounge|karaoke|brew|sports|night ?club|poke|hawaiian|wings|burger|bbq|barbecue|grill", blob):
        return "bold", "bar / grill / lively"
    if re.search(r"taco|taqueria|burrito|mexican|noodle|ramen|pho|dumpling|chicken|pizza|sandwich|banh mi|deli|kabob|kebab|"
                 r"halal|hot dog|fast food|meal takeaway|food court|rice|curry|bowl|teriyaki|wok|chinese|thai|vietnamese", blob) \
            or (price == "PRICE_LEVEL_INEXPENSIVE" and any(x in svc for x in ("Takeout", "Delivery"))):
        return "market", "counter-service / takeout"
    return ("market" if any(x in svc for x in ("Takeout", "Delivery")) else "bold"), "default for this kind of place"


def lead_key(a: dict) -> str:
    r = a["restaurant"]
    return (r.get("google") or {}).get("place_id") or (r.get("osm") or {}).get("id") or f"{r['name']}|{r.get('address', '')}"


def site_slug(a: dict) -> str:
    return f"{slugify(a['restaurant']['name'])[:40]}-{hashlib.sha1(lead_key(a).encode()).hexdigest()[:6]}"


# ---------------------------------------------------------------- hours
def _hhmm(p: dict) -> str:
    return f"{p.get('hour', 0):02d}:{p.get('minute', 0):02d}"


def _pretty(t: str) -> str:
    h, m = map(int, t.split(":"))
    ap = "pm" if 12 <= h < 24 else "am"
    h = h % 12 or 12
    return f"{h}:{m:02d}{ap}" if m else f"{h}{ap}"


def hours_from(data: dict) -> tuple[dict, list]:
    """Google opening periods -> ({'Monday': [['11:00','21:00']]}, [('Monday', '11am – 9pm'), ...])."""
    periods = data.get("periods") or []
    by_day: dict[str, list] = {d: [] for d in DAYS}
    if len(periods) == 1 and "close" not in periods[0]:      # open 24 hours
        by_day = {d: [["00:00", "23:59"]] for d in DAYS}
    else:
        for p in periods:
            o, c = p.get("open") or {}, p.get("close") or {}
            if not o:
                continue
            by_day[G_DAY[o.get("day", 0)]].append([_hhmm(o), _hhmm(c) if c else "23:59"])
    for d in by_day:
        by_day[d].sort()
    rows = []
    if any(by_day.values()):
        for d in DAYS:
            w = by_day[d]
            rows.append((d, ", ".join(f"{_pretty(o)} – {_pretty(c)}" for o, c in w) if w else "Closed"))
    elif data.get("hours_text"):     # fall back to Google's text, e.g. "Monday: 11:00 AM – 9:00 PM"
        for line in data["hours_text"]:
            if ":" in line:
                d, t = line.split(":", 1)
                rows.append((d.strip(), t.strip()))
    return {d: v for d, v in by_day.items() if v}, rows


def jsonld(data: dict, by_day: dict, hero: str) -> str:
    spec = []
    for d, wins in by_day.items():
        for o, c in wins:
            spec.append({"@type": "OpeningHoursSpecification", "dayOfWeek": d, "opens": o, "closes": c})
    obj = {"@context": "https://schema.org", "@type": "Restaurant", "name": data["name"],
           "servesCuisine": data["cuisine"], "address": data["address"]}
    if data.get("phone_intl") or data.get("phone"):
        obj["telephone"] = data.get("phone_intl") or data["phone"]
    if data.get("lat") is not None:
        obj["geo"] = {"@type": "GeoCoordinates", "latitude": data["lat"], "longitude": data["lng"]}
    if spec:
        obj["openingHoursSpecification"] = spec
    if hero:
        obj["image"] = f"images/{hero}"
    if data.get("menu_url"):
        obj["hasMenu"] = data["menu_url"]
    if data.get("email"):
        obj["email"] = data["email"]
    same = [v for v in data.get("socials", {}).values() if v]
    if same:
        obj["sameAs"] = same
    if data.get("maps_url"):
        obj["hasMap"] = data["maps_url"]
    return json.dumps(obj, ensure_ascii=False).replace("</", "<\\/")


# ---------------------------------------------------------------- copy (facts only)
def _join(xs: list[str]) -> str:
    xs = [x for x in xs if x]
    return xs[0] if len(xs) == 1 else ", ".join(xs[:-1]) + " & " + xs[-1] if xs else ""


def context(data: dict, theme: dict) -> dict:
    name, cuisine, city = data["name"], data["cuisine"], data["city"]
    photos = data["photos"]
    hero = photos[0] if photos else None
    by_day, rows = hours_from(data)
    tel = re.sub(r"[^\d+]", "", data.get("phone_intl") or data.get("phone") or "")

    # What kind of place it is decides the wording (builder/wording.py); the owner's Brand notes can push it further
    notes = wd.from_notes(data.get("brand_notes", ""))
    kind = wd.place_kind(data, notes)
    w = wd.words(kind, data)
    has_menu = bool(data.get("menu_url") or data.get("menu_image"))
    menu_href = data.get("menu_url") or (f"images/{data['menu_image']}" if data.get("menu_image") else "")

    takeaway = any(x in (data.get("services") or []) for x in ("Takeout", "Delivery", "Curbside pickup"))
    book_first = data.get("reserve_url") and (not data.get("order_url") or not takeaway)
    if book_first:
        primary = {"label": "Book a Table", "href": data["reserve_url"], "ext": True}
    elif data.get("order_url"):
        primary = {"label": w["order_label"] or "Order Now", "href": data["order_url"], "ext": True}
    elif kind != "restaurant" and has_menu and not tel:
        primary = {"label": w["menu_label"], "href": menu_href, "ext": bool(data.get("menu_url"))}
    elif kind != "restaurant" and tel:
        primary = {"label": w["call_label"], "href": f"tel:{tel}", "ext": False}
    elif tel:
        takes_orders = any(x in (data.get("services") or []) for x in ("Takeout", "Delivery", "Curbside pickup"))
        primary = {"label": "Call to Order" if takes_orders else "Call Us", "href": f"tel:{tel}", "ext": False}
    else:
        primary = {"label": "Get Directions", "href": data.get("maps_url") or "#visit", "ext": bool(data.get("maps_url"))}

    actions = []
    if tel:
        actions.append({"label": "Call", "href": f"tel:{tel}", "icon": ICONS["call"], "ext": False})
    if data.get("maps_url"):
        actions.append({"label": "Directions", "href": data["maps_url"], "icon": ICONS["map"], "ext": True})
    if book_first:
        actions.append({"label": "Book", "href": data["reserve_url"], "icon": ICONS["order"], "ext": True, "main": True})
    elif data.get("order_url"):
        actions.append({"label": "Order", "href": data["order_url"], "icon": ICONS["order"], "ext": True, "main": True})
    else:
        actions.append({"label": "Menu", "href": "#menu", "icon": ICONS["menu"], "ext": False, "main": True})

    ways = []
    if "Dine-in" in (data.get("services") or []):
        ways.append({"label": "Dine in", "note": "Come sit down", "icon": ICONS["dine"], "href": "#visit", "ext": False})
    if "Takeout" in (data.get("services") or []) or "Curbside pickup" in (data.get("services") or []):
        ways.append({"label": "Pick up", "note": "Order ahead" if data.get("order_url") or tel else "Grab and go", "icon": ICONS["bag"],
                     "href": data.get("order_url") or (f"tel:{tel}" if tel else ""), "ext": bool(data.get("order_url"))})
    if "Delivery" in (data.get("services") or []):
        ways.append({"label": "Delivery", "note": "To your door", "icon": ICONS["car"],
                     "href": data.get("order_url") or "", "ext": bool(data.get("order_url"))})
    if tel:
        ways.append({"label": "Call us", "note": data.get("phone", ""), "icon": ICONS["call"], "href": f"tel:{tel}", "ext": False})

    words = name.split()
    title_main, title_accent = (" ".join(words[:-1]), words[-1]) if 2 <= len(words) <= 5 and len(name) <= 32 else (name, "")
    city_short = city.split(",")[0]
    svc = data.get("services") or []
    dining = [s for s in svc if s in ("Dine-in", "Takeout", "Delivery", "Curbside pickup")]

    by_late = any(c >= "22:00" or c < o for wins in by_day.values() for o, c in wins)
    hero_line = data["summary"]
    if not hero_line:
        noun = cuisine.lower() if cuisine.lower() not in ("restaurant", "food") else "restaurant"
        street = wd.street_of(data.get("short_address", ""))
        hero_line = (f"{w['spot']} on {street}." if w["spot"] and street else f"{w['spot']} in {city_short}." if w["spot"]
                     else f"Your neighborhood {noun} in {city_short}.")
        extras = []
        if dining:
            extras.append(_join([s.lower() for s in dining]).capitalize())
        if len(by_day) == 7:
            extras.append("open 7 days" + (", late" if by_late else ""))
        elif by_late:
            extras.append("open late")
        if extras:
            hero_line += " " + ", ".join(extras)[0].upper() + ", ".join(extras)[1:] + "."
    noun = cuisine.lower() if cuisine.lower() not in ("restaurant", "food") else "restaurant"
    article = "an" if noun[:1] in "aeiou" else "a"
    about_lead = data["summary"] or f"{name.rstrip('.。 ')} is {article} {noun} at {data['short_address']}."
    about_paras = [p for p in re.split(r"(?<=[.!?])\s{2,}|\n+", data["about"]) if p.strip()] if data["about"] else []
    if not about_paras:
        bits = []
        if dining:
            bits.append(f"Join us for {_join([s.lower() for s in dining])}.")
        if data.get("rating") and data.get("reviews_count"):
            bits.append(f"Guests rate us {data['rating']} out of 5 across {data['reviews_count']} Google reviews.")
        about_paras = [" ".join(bits)] if bits else []

    why = []
    if data.get("rating") and data.get("reviews_count"):
        why.append({"title": f"{data['rating']}★ on Google", "text": f"Rated by {data['reviews_count']} guests and counting."})
    if dining:
        why.append({"title": _join(dining), "text": (w["ways_text"] or "Eat in, pick up, or have it brought to you.") if len(dining) > 1 else f"{dining[0]} available."})
    open_days = len(by_day)
    late = any(c >= "22:00" or c < o for wins in by_day.values() for o, c in wins)
    if open_days == 7:
        why.append({"title": "Open 7 days", "text": (w["week_text"] or "Whenever the craving hits, we're here.") + (" Open late, too." if late else "")})
    elif late:
        why.append({"title": "Open late", "text": "Here for the late-night crowd."})
    extra = [s for s in svc if s not in dining][:3]
    if extra and len(why) < 3:
        why.append({"title": _join(extra), "text": "A little something for everyone."})
    if len(why) < 3:
        why.append({"title": f"Right in {city_short}", "text": data["short_address"]})

    ticker = list(dict.fromkeys([cuisine, *dining, *extra[:2], city_short]
                                + ([f"{data['rating']}★ on Google"] if data.get("rating") else [])))

    rest = photos[1:]
    about_pics = rest[:2]
    case_pics = rest[2:6] if len(rest) >= 6 else []
    gal_src = rest[6:] if len(rest) > 6 else rest[2:]
    pattern = ["tall", "", "wide", "", "", "tall", "", ""]
    gallery = [dict(p, cls=pattern[i % len(pattern)]) for i, p in enumerate(gal_src[:7])]

    if kind != "restaurant":  # never falls back to food wording when the menu isn't online
        menu_blurb = (w["menu_blurb_has"] if data.get("menu_url") else w["menu_blurb_photo"] if data.get("menu_image")
                      else w["menu_blurb_none"])
    else:
        menu_blurb = ("Browse the full menu, then order online or give us a call." if data.get("menu_url")
                      else "Here's our menu. Give us a call and we're happy to help you choose." if data.get("menu_image")
                      else "See our dishes and prices on Google, or give us a call. We're happy to help you choose.")
    desc = data["summary"] or f"{name}: {cuisine.lower()} in {city}."
    if data.get("rating"):
        desc += f" Rated {data['rating']}★ by {data['reviews_count']} Google reviewers."
    if by_day:
        desc += " Hours, menu, directions" + (" and online ordering." if data.get("order_url") else " and phone.")
    data["mark"] = monogram(name)
    cta_title = w["cta_title"] or "Hungry yet?"
    call_label = w["call_label"] or ("Call to Order" if takeaway else "Call Us")
    if notes["banned"]:  # the owner's banned words stay out of the headline and buttons
        b = notes["banned"]
        cta_title = wd.scrub(cta_title, b, "Come see us soon.") or "See you soon."
        call_label = wd.scrub(call_label, b, "Call Ahead") or "Call Us"
        primary["label"] = wd.scrub(primary["label"], b, "Call Ahead" if primary["href"].startswith("tel:") else "See the Menu") or "Visit Us"
        hero_line = wd.scrub(hero_line, b, f"{name} in {city_short}.")
        menu_blurb = wd.scrub(menu_blurb, b, "Give us a call and we'll walk you through the menu.")
        for x in why:
            x["text"] = wd.scrub(x["text"], b, "")
        w = dict(w)
        for k_, default, neutral in (("visit_title", "Come hungry", "Come visit"), ("menu_title", "What's cooking", "On the menu"),
                                     ("cater_title", "Feeding a crowd?", "Hosting a crowd?"),
                                     ("cater_text", "Office lunches, parties and family gatherings. Tell us what you need and we'll take care of the food.",
                                      "Office lunches, parties and family gatherings. Tell us what you need."),
                                     ("photo_word", "Dish at", "Photo at"), ("atmos_word", "Food and atmosphere at", "Inside")):
            w[k_] = wd.scrub(w[k_] or default, b, neutral) or neutral
    return {
        "d": data, "t": theme, "hero": hero, "tel": tel, "primary": primary, "actions": actions[:3], "takeaway": takeaway,
        "photos": photos, "ways": ways, "v": sum(map(ord, name)) % 7,
        "title_main": title_main, "title_accent": title_accent, "hero_line": hero_line,
        "meta_desc": desc[:300], "initial": monogram(name),
        "about_title": "Our story" if data["about"] else f"Welcome to {name}" if len(name) < 26 else "Welcome",
        "about_lead": about_lead, "about_paras": about_paras, "about_pics": about_pics,
        "why": why[:3], "why_title": f"Why {city_short} loves us" if len(city_short) < 18 else "Why guests love us",
        "ticker": ticker, "case_pics": case_pics, "gallery": gallery,
        "cater_photo": photos[-1] if photos else None, "menu_blurb": menu_blurb,
        "hours_rows": rows, "hours_json": json.dumps(by_day),
        "jsonld": jsonld(data, by_day, hero["file"] if hero else ""),
        "map_q": f"{data['name']}, {data['address']}",
        "cta_title": cta_title, "cta_line": f"{primary['label']}, or stop by {data['short_address']}.",
        "kind": kind, "w": w, "call_label": call_label, "menu_href": menu_href,
        "menu_label": w["menu_label"] or "View Full Menu",
    }


def render(data: dict, theme: dict, layout: str = "bold") -> tuple[str, dict]:
    env = Environment(loader=FileSystemLoader(TEMPLATES), autoescape=select_autoescape(["html"]))
    ctx = context(data, theme)
    ctx["layout"] = layout
    return env.get_template(f"layouts/{layout}.html").render(**ctx), ctx


# ---------------------------------------------------------------- grade the new site with the scanner
class _Quiet(SimpleHTTPRequestHandler):
    def log_message(self, *a):
        pass


def grade(site_dir: Path, data: dict, lead: dict, say=lambda m: None) -> tuple[Audit, dict]:
    """Serve the built site on 127.0.0.1 for a moment and run the same 23-point audit on it."""
    srv = ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(_Quiet, directory=str(site_dir)))
    srv.handle_error = lambda *a: None  # the audit's https probe hits this plain-http server; that's expected
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{srv.server_address[1]}/index.html"
    try:
        r = Restaurant(name=data["name"], website=url, address=data["address"], phone=data.get("phone", ""),
                       google=(lead["restaurant"].get("google") or {}))
        with Renderer(site_dir / "shots") as rd:
            if not rd.available:
                say(f"Phone & desktop test skipped ({rd.reason}); grading the code only")
            a = audit(r, rd if rd.available else None, "new")
    finally:
        srv.shutdown()
    # HTTPS, own domain and hosting happen when it's published, not in a local preview.
    for c in a.checks:
        if c.num in (7, 8, 18):
            c.status, c.detail, c.missing = MANUAL, "Set up at launch (preview runs on this computer)", ""
    score(a)
    return a, a.screenshots


# ---------------------------------------------------------------- main entry
def lead_option(scan_id: str, key: str, name: str) -> str:
    st = REPORTS / scan_id / "status.json"
    try:
        return str(json.loads(st.read_text()).get(key, {}).get(name) or "")
    except (OSError, json.JSONDecodeError):
        return ""


def user_links(scan_id: str, key: str) -> list[str]:
    """Links you pasted into 'Links you found' for this lead in the app."""
    st = REPORTS / scan_id / "status.json"
    try:
        return [u for u in (json.loads(st.read_text()).get(key, {}).get("links") or []) if u.startswith("http")]
    except (OSError, json.JSONDecodeError):
        return []


def _is_owner(credit: str, name: str) -> bool:
    a = re.sub(r"[^a-z0-9]", "", credit.lower())
    b = re.sub(r"[^a-z0-9]", "", name.lower())
    return bool(a) and len(a) >= 4 and (a in b or b[:10] in a)


def palette_inputs(scan_id: str, lead: dict, data: dict, images: Path) -> dict:
    """What to read colors from: their current site (redesigns), else their logo and photos."""
    shot = (lead.get("screenshots") or {}).get("desktop")
    site_shot = REPORTS / scan_id / "screenshots" / shot if shot else None
    photos = data.get("photos") or []
    own = [images / p["file"] for p in photos if p.get("source") == "their site" or _is_owner(p.get("credit", ""), data["name"])]
    rest = [images / p["file"] for p in photos if images / p["file"] not in own]
    # Their colors are only theirs on a custom site. Tock, Toast, Clover, SkyTab, Instagram and other platform
    # pages use the platform's colors, so those fall back to the logo and photos.
    has_site = data.get("site_status") == "has_site" and classify_url(data.get("old_site") or "")[0] == "has_site"
    return {"site_shot": site_shot if has_site and site_shot and site_shot.exists() else None,
            "css_colors": data.get("brand_colors") if has_site else None,
            "logo": images / data["logo"] if data.get("logo") else None,
            "owner_photos": own, "photos": rest}


def find_lead(scan_id: str, key: str) -> tuple[dict, dict]:
    data = json.loads((REPORTS / scan_id / "leads.json").read_text())
    for a in data["results"]:
        if lead_key(a) == key:
            return a, data.get("meta", {})
    raise KeyError("Lead not found in this scan")


def build_site(scan_id: str, key: str, emit=lambda kind, d: None) -> dict:
    load_env(override=True)
    lead, meta = find_lead(scan_id, key)
    name = lead["restaurant"]["name"]
    why = lead_franchise_reason(lead)
    if why and not meta.get("include_chains"):
        raise ValueError(f"{name} looks like a franchise ({why}); franchises won't hire a local web designer")
    slug = site_slug(lead)
    out = REPORTS / scan_id / "sites" / slug
    # Keep downloaded images between rebuilds (no repeat Google charges); refresh everything else.
    for f in ("index.html", "build.json"):
        (out / f).unlink(missing_ok=True)
    shutil.rmtree(out / "shots", ignore_errors=True)
    (out / "images").mkdir(parents=True, exist_ok=True)
    cache = REPORTS / scan_id / "sites" / ".cache"
    cache.mkdir(parents=True, exist_ok=True)
    say = lambda m: emit("log", {"msg": m, "key": key})

    say(f"Collecting {name}'s details from Google" + (" and their current site" if lead.get("site_status") == "has_site" else ""))
    extra = user_links(scan_id, key)
    say("Following their links: site pages, link-in-bio pages" + (f", and {len(extra)} link(s) you added" if extra else ""))
    data = gather(lead, out / "images", cache, extra_links=extra)
    # Their logo: one you uploaded wins; then clean it up so it can be featured (see builder/logo.py)
    from builder import logo as logos
    mine = logos.owner_logo(REPORTS / scan_id / "brand", lead_option(scan_id, key, "logo_file"), out / "images")
    if mine:
        data["logo"], data["logo_from"] = mine, "you (uploaded)"
        say("Using the logo you uploaded")
    data["logo_round"] = False
    if data.get("logo"):
        data["logo"], data["logo_round"] = logos.prepare(out / "images" / data["logo"])
        data["todo"] = [t for t in data.get("todo", []) if not t.startswith("Logo:")]
    # Their menu: a photo of it you uploaded ("Their menu") is shown in the menu section until a menu link turns up
    menu_pic = logos.owner_file(REPORTS / scan_id / "brand", lead_option(scan_id, key, "menu_file"), out / "images", "menu-owner")
    data["menu_image"] = "" if data.get("menu_url") else menu_pic
    if data["menu_image"]:
        say("Using the menu photo you uploaded")
        data["todo"] = [("Menu: showing the menu photo you uploaded; type it in as a text menu (items + prices) when they "
                         "share a clear copy" if t.startswith("Menu:") else t) for t in data.get("todo", [])]
    data["brand_notes"] = lead_option(scan_id, key, "brand_notes")
    if data["brand_notes"]:
        say(f"Your brand notes: {data['brand_notes'][:120]}")
    found = {k: len(v) for k, v in data["research"]["found"].items()}
    if found:
        say("Found " + ", ".join(f"{n} {k.replace('social:', '')}" for k, n in found.items()) + " link(s)")
    if data.get("old_site") and classify_url(data["old_site"])[0] != "has_site":
        data["brand_colors"], data["fonts"] = [], []  # a platform page's styling isn't theirs
    pal = palette.derive(**palette_inputs(scan_id, lead, data, out / "images"))
    theme = pick(data["cuisine"], data["name"], data["types"], data["brand_colors"], pal, data.get("fonts"))
    data["palette_from_site"] = theme["palette_from"] == "their current website"
    say(f"Designing: colors from {theme['palette_from']}" + (f", their font {theme['display']}" if theme.get("font_from") else "")
        + f", {len(data['photos'])} photos, {len(data['reviews'])} reviews")
    layout, layout_why = choose_layout(data, lead_option(scan_id, key, "layout"))
    say(f"Layout: {layout} ({layout_why})")
    html, ctx = render(data, theme, layout)
    (out / "index.html").write_text(html, encoding="utf-8")
    say(f"Wording for a {dict(drinks='drinks spot', sweets='bakery / dessert shop').get(ctx['kind'], 'restaurant')}"
        + (f" ({ctx['w']['drink']})" if ctx["w"].get("drink") else ""))
    if ctx["kind"] != "restaurant":
        left = wd.food_words_in(html)
        if left:
            say("Food-only words still on the page (check the reviews): " + ", ".join(left))

    say("Grading the new site with the 23-point checklist")
    new, shots = grade(out, data, lead, say)
    changes, kept = ch.compute(lead, data, [c.to_dict() for c in new.checks], ctx["primary"]["label"], ctx["kind"])
    todo = list(data["todo"])
    if not any(c.num == 23 and c.status == "pass" for c in new.checks):
        todo.append("Analytics: add free Cloudflare Web Analytics at launch so the owner can see visits")
    if data["socials"].get("instagram"):
        todo.append("Instagram: ask permission to use their Instagram photos (and add a live feed if they want it)")
    else:
        todo.append("Instagram: none found; ask if they have one to link")

    result = {
        "scan_id": scan_id, "key": key, "slug": slug, "name": data["name"],
        "built": dt.datetime.now().isoformat(timespec="seconds"),
        "path": f"sites/{slug}/index.html",
        "old": {"status": lead.get("site_status"), "url": data["old_site"], "score": lead.get("site_score", 0),
                "screenshots": lead.get("screenshots") or {}},
        "new": {"score": new.site_score, "screenshots": {k: f"shots/{v}" for k, v in shots.items()},
                "checks": [c.to_dict() for c in new.checks]},
        "changes": changes, "kept": kept, "todo": todo,
        "layout": layout, "layout_why": layout_why,
        "theme": {**{k: theme[k] for k in ("name", "accent", "ink", "paper", "display")},
                  "accent2": theme.get("accent2"), "palette_from": theme["palette_from"], "dark": bool(theme.get("dark")),
                  "font_from": theme.get("font_from", ""), "swatches": theme.get("swatches") or
                  [theme["paper"], theme["accent"], theme.get("accent2"), theme["ink"]]},
        "research": data["research"],
        # Who they are, for tailoring the outreach email to this restaurant (mailer/)
        "brand": {"summary": data.get("summary", ""), "about": (data.get("about") or "")[:900],
                  "description": (data.get("description") or "")[:400], "price_level": data.get("price_level", ""),
                  "short_address": data.get("short_address", ""), "kind": data.get("cuisine", ""),
                  "place_kind": ctx["kind"], "menu_image": data.get("menu_image", ""),
                  "reviews": [{k: rv.get(k) for k in ("text", "rating", "when")} for rv in data.get("reviews") or []],
                  "has_logo": bool(data.get("logo")), "logo": data.get("logo") or "",
                  "logo_from": data.get("logo_from", ""), "logo_round": bool(data.get("logo_round")),
                  "notes": data.get("brand_notes", ""), "photos": len(data.get("photos") or []),
                  "instagram": (data.get("socials") or {}).get("instagram", "")},
        "facts": {k: data[k] for k in ("cuisine", "city", "address", "phone", "email", "rating", "reviews_count",
                                       "maps_url", "order_url", "menu_url", "reserve_url", "catering_url", "socials", "services")},
        "photo_credits": [{k: p.get(k) for k in ("file", "source", "credit", "credit_url")} for p in data["photos"]],
    }
    say("Looking for the owner's email for outreach")
    from mailer.contacts import apply_contact
    c = apply_contact(result)
    say(f"Email: {c['email']} (from {c['source']})" if c.get("email") else c.get("note") or "No email found")
    (out / "build.json").write_text(json.dumps(result, indent=1), encoding="utf-8")
    say(f"Done: new site scores {new.site_score}/100 (was {lead.get('site_score', 0)})")
    try:
        reports.refresh(result)
    except Exception as e:  # the site itself is fine; only the overview pages failed
        say(f"Couldn't update the overview pages: {e}")
    emit("built", {"key": key, "build": result})
    return result


def list_builds(scan_id: str) -> dict:
    """{lead_key: build.json} for every site built from this scan."""
    out = {}
    for f in (REPORTS / scan_id / "sites").glob("*/build.json"):
        try:
            b = json.loads(f.read_text())
            em = f.parent / "email.json"
            if em.exists():
                b["email"] = json.loads(em.read_text())
            out[b["key"]] = b
        except (json.JSONDecodeError, KeyError):
            continue
    return out
