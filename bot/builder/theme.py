"""Pick colors and fonts for a restaurant: their own brand color if their current site has one,
otherwise a palette that suits the cuisine."""
from __future__ import annotations

import colorsys
import re

from builder import palette

# (keywords, palette). Fonts are Google Fonts.
PRESETS = [
    (r"taco|mexican|taqueria|burrito|latin|salvador|pupusa|peruvian|cuban",
     {"name": "fiesta", "ink": "#1d130c", "paper": "#fbf3e8", "accent": "#d9481c", "accent2": "#f2b134",
      "display": "Bricolage Grotesque", "display_w": "800", "upper": False}),
    (r"sushi|japanese|ramen|izakaya|yakitori|udon|omakase|katsu|teriyaki|shabu|tori",
     {"name": "washi", "ink": "#141414", "paper": "#f5f1ea", "accent": "#c8361f", "accent2": "#1f3b4d",
      "display": "Shippori Mincho B1", "display_w": "800", "upper": False}),
    (r"chinese|dim sum|dumpling|noodle|sichuan|szechuan|cantonese|hot pot|hotpot|taiwan|bao|wonton|beef noodle",
     {"name": "lantern", "ink": "#1a0f0f", "paper": "#fbf4ec", "accent": "#b4232a", "accent2": "#d6a23a",
      "display": "Archivo Black", "display_w": "400", "upper": True}),
    (r"korean|bbq|bibimbap|tofu|kbbq",
     {"name": "seoul", "ink": "#121417", "paper": "#f4f2ef", "accent": "#e0442f", "accent2": "#2c6e63",
      "display": "Archivo Black", "display_w": "400", "upper": True}),
    (r"thai|vietnam|pho|banh mi|lao|burmese|myanmar|filipino|indonesian|malaysian|curry|indian|nepal",
     {"name": "spice", "ink": "#14130f", "paper": "#f7f3e9", "accent": "#d97706", "accent2": "#1f6f50",
      "display": "Bricolage Grotesque", "display_w": "800", "upper": False}),
    (r"cafe|coffee|bakery|bakehouse|pastry|patisserie|donut|dessert|boba|tea|crepe|ice cream|gelato|cookie|bagel|brunch",
     {"name": "bakehouse", "ink": "#2a1d15", "paper": "#fbf6ef", "accent": "#a0522d", "accent2": "#e9b872",
      "display": "Fraunces", "display_w": "700", "upper": False}),
    (r"italian|pizza|pasta|trattoria|french|bistro|wine|mediterranean|greek|kabob|kebab|halal|lebanese|persian",
     {"name": "trattoria", "ink": "#1b1714", "paper": "#f8f3ea", "accent": "#a4332a", "accent2": "#4f6b3a",
      "display": "DM Serif Display", "display_w": "400", "upper": False}),
    (r"bar|pub|grill|tavern|brew|steak|wings|burger|karaoke|lounge|sports|chicken|fries|hot dog",
     {"name": "taproom", "ink": "#0f0f10", "paper": "#f3efe8", "accent": "#e8a317", "accent2": "#b63a2b",
      "display": "Oswald", "display_w": "700", "upper": True}),
    (r"poke|hawaiian|seafood|fish|oyster|crab|lobster|island",
     {"name": "island", "ink": "#0d0d0d", "paper": "#f6f1e9", "accent": "#d7262b", "accent2": "#127c8a",
      "display": "Archivo Black", "display_w": "400", "upper": True}),
]
DEFAULT = {"name": "classic", "ink": "#121212", "paper": "#f6f2ec", "accent": "#d7462b", "accent2": "#2f5d50",
           "display": "Archivo Black", "display_w": "400", "upper": True}


def _hex(rgb):
    return "#" + "".join(f"{max(0, min(255, round(c * 255))):02x}" for c in rgb)


def _rgb(h):
    return tuple(int(h[i:i + 2], 16) / 255 for i in (1, 3, 5))


def shade(h: str, f: float) -> str:
    """Darken (f<1) or lighten (f>1) a hex color."""
    hh, l, s = colorsys.rgb_to_hls(*_rgb(h))
    return _hex(colorsys.hls_to_rgb(hh, max(0, min(1, l * f)), s))


def contrast_on_white(h: str) -> float:
    lum = lambda c: c / 12.92 if c <= .03928 else ((c + .055) / 1.055) ** 2.4
    r, g, b = (lum(c) for c in _rgb(h))
    L = .2126 * r + .7152 * g + .0722 * b
    return 1.05 / (L + .05)


def pick(cuisine: str, name: str, types: list[str], brand_colors: list[str], pal: dict | None = None,
         fonts: list[str] | None = None) -> dict:
    """pal: colors read from the restaurant itself (palette.derive). Without it, a cuisine palette
    (tinted with their brand color if their site has one). fonts: their own Google Fonts, kept on redesigns."""
    blob = " ".join([cuisine, name, " ".join(types)]).lower().replace("_", " ")
    theme = dict(next((p for rx, p in PRESETS if re.search(rx, blob)), DEFAULT))
    theme["palette_from"] = "a palette chosen for the cuisine"
    if pal:
        theme.update({k: pal[k] for k in ("paper", "ink", "accent_raw", "accent2", "dark", "swatches")})
        theme["palette_from"] = pal["source"]
    elif brand_colors:
        theme["accent_raw"] = brand_colors[0]
        theme["palette_from"] = "their brand color + a cuisine palette"
    if fonts:
        f = fonts[0]
        heavy = [w for w in f["weights"] if w <= 800]
        theme["display"], theme["display_w"], theme["upper"] = f["family"], str(max(heavy or [400])), False
        theme["font_from"] = "their current website"
    palette.finish(theme)
    fam = theme["display"].replace(" ", "+")
    theme["fonts_url"] = (f"https://fonts.googleapis.com/css2?family={fam}:wght@{theme['display_w']}"
                          f"&family=Inter:wght@400;500;600;700&display=swap")
    return theme
