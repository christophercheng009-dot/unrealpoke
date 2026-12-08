"""Get a restaurant's logo ready to feature on its site.

- A logo you upload in the app (per lead, "Their logo") always wins over one the builder found.
- A plain white (or near-white) background around the logo is made transparent, and empty margins are trimmed, so the
  logo sits cleanly on any background and its colors (not the white) drive the palette.
- Round badge logos (like a coin or stamp) are detected, so the site shows them as circles."""
from __future__ import annotations

import shutil
from pathlib import Path

try:
    from PIL import Image, ImageDraw
except ImportError:   # Pillow is in requirements.txt; without it the logo is used as-is
    Image = None

SENTINEL = (255, 0, 255)


def owner_logo(brand_dir: Path, file_name: str, images: Path) -> str:
    """Copy the logo you uploaded for this lead into the site's images. Returns its file name or ''."""
    return owner_file(brand_dir, file_name, images, "logo-owner")


def owner_file(brand_dir: Path, file_name: str, images: Path, stem: str) -> str:
    """Copy a file you uploaded for this lead (logo, menu photo) into the site's images as <stem>.<ext>."""
    if not file_name:
        return ""
    src = (brand_dir / file_name).resolve()
    if brand_dir.resolve() not in src.parents or not src.exists():
        return ""
    dest = images / f"{stem}{src.suffix.lower()}"
    shutil.copyfile(src, dest)
    return dest.name


def prepare(path: Path) -> tuple[str, bool]:
    """(file name to use, is it a round badge). Writes logo-clean.png next to it when it cleaned something."""
    if Image is None or path.suffix.lower() == ".svg" or not path.exists():
        return path.name, False
    try:
        im = Image.open(path).convert("RGBA")
    except Exception:
        return path.name, False
    w, h = im.size
    if w < 32 or h < 32:
        return path.name, False
    corners = [(0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1)]
    px = im.load()
    light = all(px[c][3] < 20 or min(px[c][:3]) >= 232 for c in corners)
    changed = False
    if light and not all(px[c][3] < 20 for c in corners):
        # flood the white background from each corner and make it transparent (inside white details stay)
        rgb = Image.new("RGB", im.size, (255, 255, 255))
        rgb.paste(im, mask=im.split()[3])
        for c in corners:
            if rgb.getpixel(c) != SENTINEL:
                ImageDraw.floodfill(rgb, c, SENTINEL, thresh=40)
        mask = rgb.load()
        filled = sum(1 for y in range(0, h, 4) for x in range(0, w, 4) if mask[x, y] == SENTINEL)
        if filled < 0.85 * ((w + 3) // 4) * ((h + 3) // 4):   # not a mostly-white logo
            for y in range(h):
                for x in range(w):
                    if mask[x, y] == SENTINEL:
                        px[x, y] = (255, 255, 255, 0)
            changed = True
    box = im.getbbox() if changed or any(px[c][3] < 20 for c in corners) else None
    if box and (box[2] - box[0] < w - 2 or box[3] - box[1] < h - 2):
        im = im.crop(box)
        changed = True
    rw, rh = im.size
    a = im.split()[3].load()
    # round: transparent corners, solid at the middle of each edge, and about square
    round_badge = 0.9 <= rw / rh <= 1.1 and all(a[c] < 20 for c in [(0, 0), (rw - 1, 0), (0, rh - 1), (rw - 1, rh - 1)]) \
        and all(a[c] > 200 for c in [(rw // 2, 2), (rw // 2, rh - 3), (2, rh // 2), (rw - 3, rh // 2)])
    if not changed:
        return path.name, round_badge
    out = path.with_name("logo-clean.png")
    im.save(out, optimize=True)
    return out.name, round_badge
