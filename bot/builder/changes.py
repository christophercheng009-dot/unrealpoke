"""What the new site changes compared with their current one, and why each change helps customers.
The email drafter uses this list, so every line is written for a restaurant owner, not a developer."""
from __future__ import annotations

# checklist number -> (what the new site does, why it matters to their customers)
CHANGES = {
    1: ("Menu, hours, address and an order button are right on the homepage",
        "Diners decide in seconds. If they can't see what you serve and when you're open, they pick the next result."),
    2: ("Rebuilt for phones first, with big tap-friendly buttons and a Call / Directions / Order bar pinned to the bottom of the screen",
        "Most people looking up a restaurant are on their phone, often nearby and hungry."),
    3: ("Photos are compressed and load as you scroll, so the page opens fast",
        "People leave if a page takes more than about 3 seconds. Faster pages mean more calls and orders."),
    4: ("One clear next step, repeated through the page: {primary}",
        "A single obvious button turns browsers into customers."),
    5: ("Hours and phone come straight from your Google listing, with a live 'Open now' badge",
        "Wrong or outdated info sends people elsewhere. This stays in step with Google."),
    6: ("Tap-to-call phone number and one-tap Google Maps directions",
        "Customers can call or get directions without copying anything."),
    7: ("Secure HTTPS (the padlock) when it goes live",
        "Browsers warn people away from sites marked 'Not secure'."),
    8: ("Your own web address (like yourrestaurant.com)",
        "Looks established and trustworthy, and it belongs to you."),
    9: ("Big, appetizing photos up front and a photo gallery",
        "People eat with their eyes first."),
    10: ("An About section that tells your story",
         "Customers come back for the people behind the food, not just the food."),
    11: ("Consistent colors, fonts and logo across the site and the browser tab",
         "It feels like the same place they see in person and on Instagram."),
    12: ("Your Google rating and real guest reviews shown on the page",
         "Reviews from other diners are the strongest reason for someone new to try you."),
    13: ("Larger, high-contrast text with clear headings",
         "Easy to read on any screen, including for older guests."),
    14: ("A simple menu bar: About, Menu, Reviews, Visit",
         "Anything a visitor wants is one or two taps away."),
    15: ("Set up for Google: page title, description and the restaurant details Google reads for hours and address",
         "Helps you show up when people nearby search for food."),
    16: ("Image descriptions, keyboard-friendly navigation and reduced-motion support",
         "Works for everyone, including people using screen readers."),
    18: ("Fast, reliable hosting",
         "The site stays up, so customers never hit an error page."),
    19: ("Links to your Instagram, Facebook, online ordering and Google reviews",
         "Everything about you is in one place."),
}
# The same points in words for a tea house / cafe / boba spot ("drinks") or a bakery / dessert shop ("sweets"):
# no "hungry", "appetizing" or "eat with their eyes" for places that aren't about meals (see builder/wording.py)
BY_KIND = {
    "drinks": {
        1: ("Drink menu, hours, address and a call-ahead button are right on the homepage",
            "People decide in seconds. If they can't see what you pour and when you're open, they pick the next result."),
        2: ("Rebuilt for phones first, with big tap-friendly buttons and a Call / Directions / Menu bar pinned to the bottom of the screen",
            "Most people looking up a tea or coffee spot are on their phone, often nearby and looking for somewhere to sit."),
        9: ("Big, inviting photos of your drinks and space up front, plus a photo gallery",
            "People pick a cafe by how it looks: the drinks, the seats, the feel of the place."),
        10: ("An About section that tells your story",
             "Regulars come back for the people behind the counter, not just the drinks."),
        12: ("Your Google rating and real guest reviews shown on the page",
             "Reviews from other guests are the strongest reason for someone new to try you."),
        15: ("Set up for Google: page title, description and the details Google reads for hours and address",
             "Helps you show up when people nearby search for a place like yours."),
    },
    "sweets": {
        1: ("What's in the case, hours, address and a call-ahead button are right on the homepage",
            "People decide in seconds. If they can't see your treats and when you're open, they pick the next result."),
        2: ("Rebuilt for phones first, with big tap-friendly buttons and a Call / Directions / Menu bar pinned to the bottom of the screen",
            "Most people looking up a bakery or dessert shop are on their phone, often nearby and ready for a treat."),
        9: ("Big, mouth-watering photos of your treats up front and a photo gallery",
            "A great photo of the case is what brings people through the door."),
        10: ("An About section that tells your story",
             "Customers come back for the people behind the counter, not just the treats."),
        12: ("Your Google rating and real guest reviews shown on the page",
             "Reviews from other customers are the strongest reason for someone new to try you."),
        15: ("Set up for Google: page title, description and the details Google reads for hours and address",
             "Helps you show up when people nearby search for something sweet."),
    },
}
NEW_SITE_PITCH = [1, 2, 6, 4, 12, 9, 5, 15, 8]   # order for "what you'd get" when they have no site


def _fill(text: str, ctx: dict) -> str:
    try:
        return text.format(**ctx)
    except (KeyError, IndexError):
        return text


def compute(lead: dict, data: dict, new_checks: list[dict], primary_label: str,
            kind: str = "restaurant") -> tuple[list[dict], list[dict]]:
    """Returns (changes, kept).
    changes: [{num, title, change, why, before}] for every checklist item the old site missed
             and the new site handles (or, with no old site, the main things they'd gain).
    kept:    things carried over from their current site (logo, colors, story, links)."""
    ctx = {"primary": primary_label}
    words = {**CHANGES, **BY_KIND.get(kind, {})}
    new_ok = {c["num"] for c in new_checks if c["status"] == "pass"} | {7, 8, 18}  # 7/8/18 happen at launch
    out = []
    if lead.get("site_status") in ("has_site", "directory_site"):
        for c in lead.get("checks", []):
            n = c["num"]
            if c["status"] in ("fail", "warn") and n in CHANGES and n in new_ok:
                change, why = words[n]
                if n == 10 and not data.get("about"):
                    change = "An About section, ready for your story (we'll write it with you)"
                out.append({"num": n, "title": c["title"], "change": _fill(change, ctx), "why": why,
                            "before": c.get("missing") or c.get("detail", ""), "severity": c["status"]})
        out.sort(key=lambda x: (x["severity"] != "fail", x["num"]))
    else:
        for n in NEW_SITE_PITCH:
            if n in new_ok:
                change, why = words[n]
                out.append({"num": n, "title": "", "change": _fill(change, ctx), "why": why, "before": "", "severity": "new"})

    kept = []
    if data.get("logo"):
        kept.append("Your logo")
    if lead.get("site_status") == "has_site" and (data.get("brand_colors") or data.get("palette_from_site")):
        kept.append("Your color palette")
    if data.get("fonts"):
        kept.append(f"Your font ({data['fonts'][0]['family']})")
    if data.get("about"):
        kept.append("Your story text from the current site")
    if data.get("menu_url"):
        kept.append("Your menu link")
    elif data.get("menu_image"):
        kept.append("Your menu (the photo you shared)")
    if data.get("order_url"):
        kept.append("Your online ordering link")
    if any(p.get("source") == "their site" for p in data.get("photos", [])):
        kept.append("Your own photos")
    return out, kept
