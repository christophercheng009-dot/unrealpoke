"""Wording that depends on what kind of place it is.

A tea house, coffee shop or boba spot gets drink-first copy ("Pull up a seat. The tea's ready.", "Call Ahead"),
a bakery or dessert shop gets copy about treats and the counter, and restaurants keep the food wording.
Drinks and sweets spots never say "hungry", "appetizing", "bite", "Call to Order" or other food-only phrases,
even when they have no menu online.

The owner's Brand notes per lead can push it further: "drinks first" makes it a drinks spot, and
"never say 'X'" / "avoid 'X'" / "banned words: X, Y" keeps those words out of the headline and buttons."""
from __future__ import annotations

import re

DRINKS_RX = re.compile(r"\btea\b|teahouse|tea ?house|tea ?shop|tea ?bar|\bcaf[eé]\b|coffee|koffee|espresso|roaster|"
                       r"\bboba\b|bubble ?tea|milk ?tea|juice|smoothie|matcha|kombucha", re.I)
SWEETS_RX = re.compile(r"bakery|bakehouse|bake shop|pastry|pastries|patisserie|p[aâ]tisserie|donut|doughnut|dessert|"
                       r"ice ?cream|gelato|cake|cookie|creamery|shaved ice|bingsu|confection|chocolat|sweets|crepe|"
                       r"mochi|churro", re.I)
DRINK_TYPES = {"tea_house", "cafe", "coffee_shop", "juice_shop", "cafeteria_cafe", "coffee_roastery", "coffee_stand"}
SWEET_TYPES = {"bakery", "dessert_shop", "dessert_restaurant", "ice_cream_shop", "donut_shop", "confectionery",
               "candy_store", "chocolate_shop", "pastry_shop", "cake_shop"}
# Never on a drinks or sweets site (checked by the build too)
FOOD_ONLY = ["hungry", "appetizing", "bite", "call to order", "come hungry", "craving", "what's cooking",
             "from the kitchen", "feeding a crowd", "dish at", "food at"]


def drink_word(blob: str) -> str:
    b = blob.lower()
    if re.search(r"\bboba\b|bubble ?tea|milk ?tea", b):
        return "boba"
    if re.search(r"\btea\b|teahouse|tea ?house|tea ?shop|tea ?bar|matcha", b):
        return "tea"
    if re.search(r"juice|smoothie", b):
        return "juice"
    return "coffee"


def from_notes(notes: str) -> dict:
    """What the owner's Brand notes ask for: {'drinks_first': bool, 'sweets_first': bool, 'banned': [words]}."""
    n = (notes or "").lower()
    out = {"drinks_first": bool(re.search(r"drinks?[- ]first|tea[- ]first|coffee[- ]first|drink[- ]led|lead with (the )?(drinks|tea|coffee)", n)),
           "sweets_first": bool(re.search(r"(treats?|sweets|dessert|pastr(y|ies))[- ]first", n)),
           "banned": []}
    q = r"[\"'“”‘’]"
    for m in re.finditer(rf"(?:never|don'?t|do not|avoid|no|not|without|ban)\s+(?:use\s+|say\s+|write\s+|call it\s+|the word\s+)?"
                         rf"((?:{q}[^\"'“”‘’]{{2,40}}{q}(?:\s*(?:,|or|and|/)\s*)?)+)", notes or "", re.I):
        out["banned"] += [w.strip().lower() for w in re.findall(rf"{q}([^\"'“”‘’]{{2,40}}){q}", m.group(1))]
    for m in re.finditer(r"(?:banned|ban|avoid|forbidden) words?\s*[:\-]\s*([^.\n]+)", notes or "", re.I):
        out["banned"] += [w.strip(" \"'“”‘’").lower() for w in re.split(r",|/|\bor\b|\band\b", m.group(1)) if w.strip(" \"'“”‘’")]
    out["banned"] = list(dict.fromkeys(w for w in out["banned"] if w))
    return out


def place_kind(data: dict, notes: dict | None = None) -> str:
    """'drinks' (tea house, cafe, coffee, boba), 'sweets' (bakery, dessert) or 'restaurant'.
    Decided from the name and Google's type first, then Google's other place types. A missing menu never changes it."""
    notes = notes or {}
    if notes.get("drinks_first"):
        return "drinks"
    if notes.get("sweets_first"):
        return "sweets"
    text = f"{data.get('name', '')} {data.get('cuisine', '')}"
    if re.search(r"hong kong|cha chaan|diner|bistro|brasserie|kitchen|grill|noodle|rice|pho|ramen", text, re.I) \
            and not re.search(r"\btea ?house|\bboba\b|bubble ?tea|coffee", text, re.I):
        return "restaurant"   # HK-style cafes, "cafe & grill", "noodle cafe": meals first
    if DRINKS_RX.search(text):
        return "drinks"
    if SWEETS_RX.search(text):
        return "sweets"
    if "restaurant" in (data.get("cuisine") or "").lower():
        return "restaurant"
    types = set(data.get("types") or [])
    primary = (data.get("primary_type") or "")
    if primary in DRINK_TYPES:
        return "drinks"
    if primary in SWEET_TYPES:
        return "sweets"
    if types & DRINK_TYPES and not any(t.endswith("_restaurant") for t in types):
        return "drinks"
    if types & SWEET_TYPES and not any(t.endswith("_restaurant") and t != "dessert_restaurant" for t in types):
        return "sweets"
    return "restaurant"


def street_of(short_address: str) -> str:
    """'556 Las Tunas Dr #108, Arcadia' -> 'Las Tunas Dr'."""
    s = (short_address or "").split(",")[0]
    s = re.sub(r"^\s*\d+[A-Za-z]?(-\d+)?\s+", "", s)
    s = re.sub(r"\s+(#|ste\.?\b|suite\b|unit\b|apt\.?\b|space\b).*$", "", s, flags=re.I)
    return s.strip()


def words(kind: str, data: dict) -> dict:
    """Copy for one kind of place. Empty strings mean 'use the template's restaurant wording'."""
    if kind == "drinks":
        dw = drink_word(f"{data.get('name', '')} {data.get('cuisine', '')}")
        thing = {"tea": "tea", "boba": "boba", "juice": "juice", "coffee": "coffee"}[dw]
        return {
            "kind": kind, "drink": dw,
            "call_label": "Call Ahead", "order_label": "Order Ahead", "menu_label": "See the Menu",
            "cta_title": {"tea": "Pull up a seat. The tea's ready.", "coffee": "Pull up a seat. The coffee's on.",
                          "boba": "Pull up a seat. Your boba's waiting.", "juice": "Pull up a seat. It's freshly pressed."}[dw],
            "spot": f"Your {thing} spot",
            "menu_title": {"tea": "What's brewing", "coffee": "What's brewing", "boba": "What's shaking",
                           "juice": "What's pouring"}[dw],
            "menu_fav_title": "Our favorites", "visit_title": "Come sit a while",
            "cater_title": "Hosting a get-together?",
            "cater_text": "Drinks for office meetings, parties and family gatherings. Tell us what you need and we'll take care of it.",
            "photo_word": "Drinks at", "atmos_word": "Drinks and atmosphere at",
            "ways_text": "Sit and sip, take one to go, or have it brought to you.",
            "week_text": f"{'Tea' if dw == 'tea' else 'Coffee' if dw == 'coffee' else 'Boba' if dw == 'boba' else 'Juice'} time, every day of the week.",
            "menu_blurb_has": "Browse the full drink menu, then order ahead or give us a call.",
            "menu_blurb_photo": "Here's our menu. Call ahead and your drink will be ready when you arrive.",
            "menu_blurb_none": {"tea": "Ask what's brewing today. Give us a call and we'll walk you through the teas.",
                                "coffee": "Ask what's on today. Give us a call and we'll walk you through the drinks.",
                                "boba": "Ask about today's flavors. Give us a call and we'll walk you through the drinks.",
                                "juice": "Ask what's fresh today. Give us a call and we'll walk you through the drinks."}[dw],
        }
    if kind == "sweets":
        return {
            "kind": kind, "drink": "",
            "call_label": "Call Ahead", "order_label": "Order Ahead", "menu_label": "See the Menu",
            "cta_title": "Something sweet is waiting at the counter.",
            "spot": "Your sweet spot",
            "menu_title": "Fresh at the counter", "menu_fav_title": "Our favorites", "visit_title": "Stop by the counter",
            "cater_title": "Treats for a crowd",
            "cater_text": "Birthdays, office mornings and celebrations. Tell us what you need.",
            "photo_word": "Treats at", "atmos_word": "Treats and atmosphere at",
            "ways_text": "Stay for a treat, take a box to go, or have it brought to you.",
            "week_text": "A sweet stop, any day of the week.",
            "menu_blurb_has": "See everything in the case, then order ahead or give us a call.",
            "menu_blurb_photo": "Here's our menu. Call ahead to save your favorites before they sell out.",
            "menu_blurb_none": "Ask what's fresh in the case today. Give us a call and we'll set some aside.",
        }
    return {"kind": "restaurant", "drink": "", "call_label": "", "order_label": "", "menu_label": "", "cta_title": "",
            "spot": "", "menu_title": "", "menu_fav_title": "", "visit_title": "", "cater_title": "", "cater_text": "",
            "photo_word": "", "atmos_word": "", "ways_text": "", "week_text": "",
            "menu_blurb_has": "", "menu_blurb_photo": "", "menu_blurb_none": ""}


def scrub(text: str, banned: list[str], fallback: str) -> str:
    """Text without the owner's banned words: the fallback when the text uses one (and the fallback is clean)."""
    low = (text or "").lower()
    if not any(re.search(rf"(?<![a-z]){re.escape(b)}(?![a-z])", low) for b in banned):
        return text
    return fallback if not any(b in (fallback or "").lower() for b in banned) else ""


def food_words_in(html: str) -> list[str]:
    """Food-only phrases left in a drinks or sweets page (the build reports them)."""
    low = re.sub(r"<[^>]+>", " ", html).lower().replace("&#39;", "'").replace("&amp;", "&")
    return [w for w in FOOD_ONLY if re.search(rf"(?<![a-z]){re.escape(w)}(?![a-z])", low)]
