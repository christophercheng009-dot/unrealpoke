"""Optional real-browser checks with Playwright: phone + desktop rendering,
load timing, page weight, text size and contrast, plus screenshots for the pitch."""
from __future__ import annotations

import os
from pathlib import Path

MEASURE_JS = r"""
() => {
  const nav = performance.getEntriesByType('navigation')[0] || {};
  const res = performance.getEntriesByType('resource');
  let bytes = nav.transferSize || nav.encodedBodySize || 0;
  let imgBytes = 0, biggestImg = 0, biggestImgUrl = '';
  for (const r of res) {
    const b = r.transferSize || r.encodedBodySize || 0;
    bytes += b;
    if (r.initiatorType === 'img' || /\.(jpe?g|png|webp|gif|avif)(\?|$)/i.test(r.name)) {
      imgBytes += b;
      if (b > biggestImg) { biggestImg = b; biggestImgUrl = r.name; }
    }
  }
  const vw = window.innerWidth;
  const overflow = document.documentElement.scrollWidth - vw;

  // Text size + contrast on visible paragraph-ish text
  const parse = c => (c.match(/[\d.]+/g) || []).map(Number);
  const lum = ([r, g, b]) => { const f = v => { v /= 255; return v <= .03928 ? v / 12.92 : Math.pow((v + .055) / 1.055, 2.4); };
    return .2126 * f(r) + .7152 * f(g) + .0722 * f(b); };
  const bgOf = el => { while (el) { const c = getComputedStyle(el).backgroundColor; const p = parse(c);
      if (p.length >= 3 && (p.length < 4 || p[3] > .5)) return p; el = el.parentElement; } return [255, 255, 255]; };
  const els = [...document.querySelectorAll('p, li, td, span, a, div')].filter(e => {
    if (!e.offsetParent || e.closest('nav,header,footer,button')) return false;
    const own = [...e.childNodes].filter(n => n.nodeType === 3).map(n => n.textContent.trim()).join(' ');
    if (own.length < 25) return false;
    if (getComputedStyle(e).backgroundImage !== 'none') return false;
    return true;
  }).slice(0, 300);
  const sizes = [], contrasts = [];
  for (const e of els) {
    const cs = getComputedStyle(e);
    sizes.push(parseFloat(cs.fontSize));
    const fg = parse(cs.color), bg = bgOf(e);
    const L1 = lum(fg), L2 = lum(bg);
    contrasts.push((Math.max(L1, L2) + .05) / (Math.min(L1, L2) + .05));
  }
  sizes.sort((a, b) => a - b);
  const median = sizes.length ? sizes[Math.floor(sizes.length / 2)] : null;
  const lowContrast = contrasts.filter(c => c < 4.5).length;

  // Tap targets that are too small on phones
  const taps = [...document.querySelectorAll('a[href], button')].filter(e => e.offsetParent);
  const tiny = taps.filter(e => { if (e.closest('p')) return false;  // inline links in sentences are exempt
    const r = e.getBoundingClientRect(); return r.width > 0 && (r.height < 20 || r.width < 20); }).length;

  // Is a call to action visible without scrolling?
  const ctaRe = /(order|call|directions|reserve|book a table|menu)/i;
  const aboveFold = taps.some(e => { const r = e.getBoundingClientRect();
    return r.top >= 0 && r.top < window.innerHeight && ctaRe.test(e.innerText || e.getAttribute('aria-label') || ''); });

  return {
    load_ms: Math.round(nav.loadEventEnd || 0), dcl_ms: Math.round(nav.domContentLoadedEventEnd || 0),
    ttfb_ms: Math.round(nav.responseStart || 0),
    bytes, img_bytes: imgBytes, biggest_img: biggestImg, biggest_img_url: biggestImgUrl,
    overflow_px: overflow, median_font_px: median, text_samples: sizes.length,
    low_contrast: lowContrast, tap_targets: taps.length, tiny_taps: tiny, cta_above_fold: aboveFold,
  };
}
"""

LCP_JS = r"""
() => new Promise(res => {
  let v = 0;
  try {
    new PerformanceObserver(l => { for (const e of l.getEntries()) v = Math.max(v, e.startTime); })
      .observe({ type: 'largest-contentful-paint', buffered: true });
  } catch (e) {}
  setTimeout(() => res(Math.round(v)), 300);
})
"""


class Renderer:
    """Wraps one Playwright browser for the whole run. Use as a context manager."""

    def __init__(self, shots_dir: Path | None = None):
        self.shots_dir = shots_dir
        self.available = False
        self.reason = ""

    def __enter__(self):
        try:
            from playwright.sync_api import sync_playwright
        except ImportError:
            self.reason = "playwright not installed (pip install playwright && python -m playwright install chromium)"
            return self
        self._pw = sync_playwright().start()
        kw = {}
        exe = os.environ.get("CHROMIUM_PATH")
        if exe:
            kw["executable_path"] = exe
        try:
            self.browser = self._pw.chromium.launch(**kw)
            self.available = True
        except Exception as e:  # browser binary missing etc.
            self.reason = f"could not start Chromium: {str(e).splitlines()[0]}"
            self._pw.stop()
        return self

    def __exit__(self, *exc):
        if self.available:
            self.browser.close()
            self._pw.stop()

    def measure(self, url: str, slug: str) -> dict:
        out = {}
        profiles = {
            "phone": dict(viewport={"width": 390, "height": 844}, device_scale_factor=2,
                          is_mobile=True, has_touch=True,
                          user_agent="Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) "
                                     "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1"),
            "desktop": dict(viewport={"width": 1366, "height": 900}),
        }
        for name, opts in profiles.items():
            ctx = self.browser.new_context(**opts)
            page = ctx.new_page()
            try:
                page.goto(url, wait_until="domcontentloaded", timeout=30000)
                for state, ms in (("load", 15000), ("networkidle", 5000)):
                    try:
                        page.wait_for_load_state(state, timeout=ms)
                    except Exception:
                        pass  # slow trackers/widgets: measure what's there
                m = page.evaluate(MEASURE_JS)
                m["lcp_ms"] = page.evaluate(LCP_JS)
                if name == "desktop":
                    m["html"] = page.content()  # DOM after JavaScript ran (links, hours filled in by scripts)
                if self.shots_dir:
                    self.shots_dir.mkdir(parents=True, exist_ok=True)
                    p = self.shots_dir / f"{slug}-{name}.jpg"
                    page.screenshot(path=str(p), type="jpeg", quality=70)
                    m["screenshot"] = p.name
                out[name] = m
            except Exception as e:
                out[name] = {"error": str(e).splitlines()[0][:200]}
            finally:
                ctx.close()
        return out
