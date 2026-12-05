"""Work out a site's colors from the restaurant itself instead of a stock palette.

Redesigns keep the colors of their current site: background, dark color, main and second brand colors,
read from a screenshot of that site plus its CSS. Only contrast is adjusted, so text stays readable.
New sites take their colors from the logo and the restaurant's own photos (owner-posted photos count
more than customer ones), so the site feels like walking in: a dim, moody room gives a dark site,
a bright cafe a light one."""
from __future__ import annotations

import colorsys
from pathlib import Path

try:
    from PIL import Image
except ImportError:  # pip install pillow; without it the cuisine palette is used
    Image = None

RGB = tuple[float, float, float]


# ---------------------------------------------------------------- color helpers
def hexc(rgb: RGB) -> str:
    return "#" + "".join(f"{max(0, min(255, round(c * 255))):02x}" for c in rgb)


def rgb(h: str) -> RGB:
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))


def hls(c: RGB) -> tuple[float, float, float]:
    return colorsys.rgb_to_hls(*c)


def from_hls(h: float, l: float, s: float) -> RGB:
    return colorsys.hls_to_rgb(h % 1, max(0, min(1, l)), max(0, min(1, s)))


def lum(c: RGB) -> float:
    f = lambda v: v / 12.92 if v <= .03928 else ((v + .055) / 1.055) ** 2.4
    r, g, b = (f(v) for v in c)
    return .2126 * r + .7152 * g + .0722 * b


def contrast(a: RGB, b: RGB) -> float:
    la, lb = sorted((lum(a), lum(b)), reverse=True)
    return (la + .05) / (lb + .05)


def until(c: RGB, against: RGB, ratio: float, darker: bool) -> RGB:
    """Darken or lighten c (keeping its hue) until it reaches `ratio` contrast against `against`."""
    h, l, s = hls(c)
    for _ in range(40):
        if contrast(c, against) >= ratio:
            break
        l = l - .025 if darker else l + .025
        c = from_hls(h, l, s)
    return c


def hue_gap(a: float, b: float) -> float:
    d = abs(a - b) % 1
    return min(d, 1 - d) * 360


# ---------------------------------------------------------------- reading images
def image_colors(path: Path, k: int = 8) -> list[tuple[RGB, float]]:
    """Main colors of an image with the share of the picture each covers. Transparent pixels are ignored."""
    if Image is None or not path or not Path(path).exists() or Path(path).suffix.lower() == ".svg":
        return []
    try:
        im = Image.open(path).convert("RGBA")
    except Exception:
        return []
    im.thumbnail((180, 180))
    px = [p[:3] for p in im.getdata() if p[3] > 200]
    if len(px) < 20:
        return []
    flat = Image.new("RGB", (len(px), 1))
    flat.putdata(px)
    q = flat.quantize(colors=k, method=0)  # median cut
    pal = q.getpalette()
    out = []
    for n, i in sorted(q.getcolors(), reverse=True):
        out.append((tuple(v / 255 for v in pal[i * 3:i * 3 + 3]), n / len(px)))
    return out


def mood(paths: list[Path]) -> dict:
    """Average brightness, saturation and warmth across photos."""
    tot = l_sum = s_sum = 0.0
    hx = hy = 0.0
    import math
    for p in paths:
        for c, share in image_colors(p, 6):
            h, l, s = hls(c)
            tot += share
            l_sum += l * share
            s_sum += s * share
            hx += math.cos(h * 2 * math.pi) * s * share
            hy += math.sin(h * 2 * math.pi) * s * share
    if not tot:
        return {}
    return {"light": l_sum / tot, "sat": s_sum / tot, "hue": (math.atan2(hy, hx) / (2 * math.pi)) % 1,
            "hue_strength": math.hypot(hx, hy) / tot}


# ---------------------------------------------------------------- picking roles
def _accents(weighted: list[tuple[RGB, float]]) -> list[RGB]:
    """Brand-like colors (clearly colored, not too dark or pale), strongest first, one per hue family."""
    cands = []
    for c, w in weighted:
        h, l, s = hls(c)
        if s >= .32 and .16 <= l <= .78:
            cands.append((w * (s + .2), c))
    cands.sort(key=lambda x: -x[0])
    picked: list[RGB] = []
    for _, c in cands:
        if all(hue_gap(hls(c)[0], hls(p)[0]) > 28 for p in picked):
            picked.append(c)
    return picked


def derive(*, site_shot: Path | None = None, css_colors: list[str] | None = None, logo: Path | None = None,
           owner_photos: list[Path] | None = None, photos: list[Path] | None = None) -> dict:
    """Returns {paper, ink, accent, accent2, dark, source, swatches} or {} if there's nothing to go on."""
    css = [rgb(c) for c in (css_colors or [])]
    site = image_colors(site_shot, 10) if site_shot else []
    logo_c = image_colors(logo, 6) if logo else []
    own = [(c, s) for p in (owner_photos or []) for c, s in image_colors(p, 6)]
    rest = [(c, s) for p in (photos or []) for c, s in image_colors(p, 6)]

    if site or css:                                   # redesign: keep their palette
        weighted = [(c, s * 3) for c, s in site] + [(c, 1.2) for c in css] + [(c, s * 2) for c, s in logo_c]
        source = "their current website"
    elif logo_c or own or rest:
        weighted = [(c, s * 3) for c, s in logo_c] + [(c, s * 1.6) for c, s in own] + [(c, s) for c, s in rest]
        source = "their logo and photos" if logo_c else "their photos"
    else:
        return {}
    accents = _accents(weighted)
    if not accents:
        return {}

    if site:
        # Their page background is the biggest flat area of the screenshot; their dark color is the
        # largest clearly-dark area (nav, footer, text).
        bg = max(site, key=lambda x: x[1])[0]
        dark = lum(bg) < .18
        darks = [c for c, s in site if hls(c)[1] < .3 and s > .015 and c != bg]
        ink = darks[0] if darks else from_hls(hls(accents[0])[0], .1, .3)
        paper = bg
        if not dark:
            h, l, s = hls(bg)
            if l < .86:                               # strong colored background: keep its hue, lighter
                paper = from_hls(h, .9, min(s, .6))
    else:
        m = mood((owner_photos or []) + (photos or []))
        dark = bool(m) and m["light"] < .3          # dim, moody room
        h = m.get("hue", hls(accents[0])[0]) if m and m.get("hue_strength", 0) > .05 else hls(accents[0])[0]
        paper = from_hls(h, .1, .18) if dark else from_hls(h, .955, .35 if m.get("hue_strength", 0) > .08 else .15)
        ink = from_hls(hls(accents[0])[0], .09, .28)
        bg = paper

    # In both modes the template uses `ink` for the nav, dark bands and footer behind white text.
    if dark:
        ink = from_hls(hls(paper)[0], max(.03, hls(paper)[1] * .55), hls(paper)[2])
    else:
        ink = until(ink, (1, 1, 1), 10, darker=True)
        paper = until(paper, ink, 8, darker=False)

    acc = accents[0]
    acc2 = accents[1] if len(accents) > 1 else from_hls(hls(acc)[0] + .5, .4, .45)
    return {"paper": hexc(paper), "ink": hexc(ink), "accent_raw": hexc(acc), "accent2": hexc(acc2),
            "dark": dark, "source": source, "swatches": [hexc(c) for c in [bg, acc, acc2, ink]]}


def finish(theme: dict) -> dict:
    """Fill in the readable variants of each color the template needs."""
    white = (1, 1, 1)
    paper, ink = rgb(theme["paper"]), rgb(theme["ink"])
    acc = rgb(theme.get("accent_raw") or theme["accent"])
    btn = until(acc, white, 4.5, darker=True)          # buttons, ticker, stamp: white text on it
    theme["accent"] = hexc(btn)
    theme["accent_dk"] = hexc(from_hls(*(lambda h, l, s: (h, l * .82, s))(*hls(btn))))
    on_dark = until(acc, ink, 4.5, darker=False)       # accent text on the dark nav / bands / hero
    theme["accent_lt"] = hexc(on_dark)
    if theme.get("dark"):
        theme["text"] = "#f4efe7"
        theme["text2"] = "#d6cec2"
        theme["muted"] = "#a99f92"
        theme["card"] = hexc(from_hls(hls(paper)[0], hls(paper)[1] + .06, hls(paper)[2]))
        theme["accent_tx"] = hexc(until(acc, paper, 4.5, darker=False))
    else:
        theme["text"] = theme["ink"]
        theme["text2"] = hexc(from_hls(hls(ink)[0], .25, hls(ink)[2] * .5))
        theme["muted"] = hexc(until(from_hls(hls(ink)[0], .42, .08), paper, 4.6, darker=True))
        theme["card"] = "#ffffff" if hls(paper)[1] > .9 else hexc(from_hls(hls(paper)[0], min(.98, hls(paper)[1] + .05), hls(paper)[2]))
        theme["accent_tx"] = hexc(until(acc, paper, 4.5, darker=True))
    mix = lambda a, b, t: hexc(tuple(x * t + y * (1 - t) for x, y in zip(a, b)))
    theme["soft"] = mix(acc, paper, .12)                          # tinted panels (Cozy layout)
    theme["soft2"] = mix(rgb(theme.get("accent2") or theme["accent"]), paper, .14)
    theme["line"] = hexc(from_hls(hls(paper)[0], hls(paper)[1] + (.08 if theme.get("dark") else -.08), hls(paper)[2]))
    return theme
