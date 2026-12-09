"""Fetch a restaurant's site and run it through the 23-point checklist,
plus checks on its Google and Yelp listings."""
from __future__ import annotations

import datetime as dt
import json
import re
from dataclasses import dataclass, field
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup

from .discover import digits
from .chains import page_franchise_reason
from .models import Audit, CheckResult, Restaurant, PASS, WARN, FAIL, MANUAL

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/126.0 Safari/537.36 RestaurantSiteAudit/1.0")
YEAR = dt.date.today().year

# ---------------------------------------------------------------- vocab
ORDER_DOMAINS = ["doordash", "ubereats", "grubhub", "postmates", "seamless", "caviar", "toasttab",
                 "chownow", "order.online", "square.site", "squareup.com", "clover.com", "slicelife",
                 "menufy", "beyondmenu", "hotplate", "olo.com", "ezcater", "owner.com", "popmenu",
                 "orderonline", "bentobox", "spoton", "gloriafood", "foodbooking", "chownow"]
RESERVE_DOMAINS = ["opentable", "resy.com", "exploretock", "sevenrooms", "yelp.com/reservations"]
MAP_DOMAINS = ["google.com/maps", "maps.google", "goo.gl/maps", "maps.app.goo.gl", "maps.apple.com", "waze.com"]
SOCIAL = {"instagram": "instagram.com", "facebook": "facebook.com", "tiktok": "tiktok.com",
          "x/twitter": ("twitter.com", "x.com/"), "yelp": "yelp.com"}
# Hosts that mean "this isn't really their own website".
SOCIAL_HOSTS = ["facebook.com", "fb.com", "instagram.com", "linktr.ee", "linkin.bio", "beacons.ai", "tiktok.com",
                "yelp.com", "google.com", "g.page", "business.site", "twitter.com", "x.com"]
ORDERING_HOSTS = ["doordash.com", "ubereats.com", "grubhub.com", "toasttab.com", "order.online", "chownow.com",
                  "seamless.com", "postmates.com", "slicelife.com", "menufy.com", "beyondmenu.com", "clover.com",
                  "square.site", "hotplate.com", "ezcater.com", "opentable.com", "resy.com", "exploretock.com",
                  "skytab.com", "mealkeyway.com", "cloveronline.com", "kwickmenu.com", "poi.place", "sevenrooms.com",
                  "toast.site", "orderonlinemenu.com", "foodbooking.com", "gloriafood.com", "menupages.com",
                  "allmenus.com", "sirved.com", "restaurantji.com", "chinesemenuonline.com", "orderspoon.com",
                  "hungerrush.com", "ordering.app", "tryotter.com", "waiter.com", "smartonlineorder.com"]
NOT_A_WEBSITE = SOCIAL_HOSTS + ORDERING_HOSTS
FREE_SUBDOMAINS = ["wixsite.com", "squarespace.com", "weebly.com", "godaddysites.com", "github.io",
                   "wordpress.com", "square.site", "business.site", "blogspot.com", "webflow.io",
                   "netlify.app", "vercel.app", "carrd.co", "site123.me", "jimdosite.com", "mystrikingly.com"]
PLATFORMS = [("Wix", r"wix\.com|_wixCIDX|wixstatic"), ("Squarespace", r"squarespace"),
             ("WordPress", r"wp-content|wp-includes"), ("GoDaddy Builder", r"godaddy|img1\.wsimg\.com"),
             ("Weebly", r"weebly"), ("Shopify", r"cdn\.shopify"), ("BentoBox", r"getbento|bentobox"),
             ("Popmenu", r"popmenu"), ("Toast Sites", r"toasttab"), ("Square Online", r"square\.site|squareup"),
             ("Webflow", r"webflow"), ("Owner.com", r"owner\.com"), ("Duda", r"dudaone|multiscreensite"),
             ("Menufy", r"menufy"), ("SpotHopper", r"spothopper"), ("GitHub Pages", r"github\.io")]
ANALYTICS = {"Google Analytics": r"googletagmanager\.com|google-analytics\.com|gtag\(",
             "Cloudflare Web Analytics": r"cloudflareinsights", "Plausible": r"plausible\.io",
             "Fathom": r"usefathom", "Umami": r"umami", "Matomo": r"matomo", "Hotjar": r"hotjar",
             "Microsoft Clarity": r"clarity\.ms", "Meta Pixel": r"connect\.facebook\.net.*fbevents|fbq\(",
             "Segment": r"segment\.(com|io)"}
IG_FEED = r"instagram\.com/(p|reel)/[^\"']+/embed|instagram-media|elfsight|lightwidget|snapwidget|behold\.(so|pictures)|juicer\.io|curator\.io|sb_instagram|taggbox|tagembed|instafeed"
SIGNUP = r"mailchimp|list-manage\.com|klaviyo|constantcontact|ctctcdn|mailerlite|sendinblue|brevo|convertkit|hotplate|textmunication|newsletter|sign up for|join our (list|club|text)|text club|vip club|subscribe"
STOCK = r"unsplash|shutterstock|istockphoto|gettyimages|pexels|pixabay|depositphotos|stock\.adobe|dreamstime"
DAY = r"(mon|tue|tues|wed|thu|thur|thurs|fri|sat|sun)(day|nesday|sday|urday)?\b"
TIME = r"\b\d{1,2}(:\d{2})?\s*(a\.?m\.?|p\.?m\.?)\b|\b\d{1,2}:\d{2}\b"
STREET = (r"\b\d{2,6}\s+([NSEW]\.?\s+)?[A-Za-z0-9.' -]{2,40}\s(st|street|ave|avenue|blvd|boulevard|rd|road|dr|drive|"
          r"way|ln|lane|pkwy|parkway|hwy|highway|ct|court|pl|place|plaza|sq|square|cir|circle|ter|terrace|"
          r"trl|trail)\b\.?")


BLOCK_CODES = (401, 403, 429, 503)
CHALLENGE_RX = re.compile(r"just a moment|cf-chl|cf_chl|attention required|captcha|access denied|are you a robot|"
                          r"ddos protection|checking your browser|request unsuccessful|incapsula|perimeterx", re.I)


def looks_blocked(status: int, html: str) -> bool:
    return status in BLOCK_CODES or (len(html) < 20000 and bool(CHALLENGE_RX.search(html[:20000])))


@dataclass
class Page:
    url: str
    final_url: str
    status: int
    html: str
    soup: BeautifulSoup
    text: str
    headers: dict
    elapsed_ms: int
    https_ok: bool = True
    http_redirects: bool | None = None
    links: list[tuple[str, str]] = field(default_factory=list)  # (absolute href, visible text)
    jsonld: list[dict] = field(default_factory=list)
    render: dict = field(default_factory=dict)

    @property
    def host(self) -> str:
        return urlparse(self.final_url).netloc.lower()

    def links_matching(self, pattern: str) -> list[tuple[str, str]]:
        rx = re.compile(pattern, re.I)
        return [(h, t) for h, t in self.links if rx.search(h) or rx.search(t)]


def normalize_url(url: str) -> str:
    url = (url or "").strip()
    if url and not re.match(r"^https?://", url, re.I):
        url = "http://" + url
    return url


def _is_directory(host: str) -> bool:
    from .findsite import is_directory
    return is_directory(host)


def classify_url(url: str) -> tuple[str, str]:
    """-> (site_status, platform host). site_status is has_site / no_site / social_only / ordering_only."""
    if not url:
        return "no_site", ""
    host = urlparse(normalize_url(url)).netloc.lower()
    host = host[4:] if host.startswith("www.") else host
    for bad in SOCIAL_HOSTS:
        if host == bad or host.endswith("." + bad):
            return "social_only", bad
    for bad in ORDERING_HOSTS:
        if host == bad or host.endswith("." + bad):
            return "ordering_only", bad
    if _is_directory(host):   # a directory page about them, e.g. name.restaurants-us.com
        return "directory_site", host if host.count(".") < 2 else host.split(".", 1)[1]
    return "has_site", host


def is_real_website(url: str) -> tuple[bool, str]:
    status, host = classify_url(url)
    if status == "no_site":
        return False, "No website listed anywhere"
    if status != "has_site":
        return False, f"'Website' is just a {host} page"
    return True, ""


def _flatten_jsonld(obj, out):
    if isinstance(obj, list):
        for o in obj:
            _flatten_jsonld(o, out)
    elif isinstance(obj, dict):
        out.append(obj)
        for k in ("@graph", "mainEntity", "itemListElement"):
            if k in obj:
                _flatten_jsonld(obj[k], out)


def fetch(url: str) -> Page:
    url = normalize_url(url)
    s = requests.Session()
    s.headers.update({"User-Agent": UA, "Accept-Language": "en-US,en;q=0.9"})
    https_ok = True
    try:
        r = s.get(url, timeout=25, allow_redirects=True)
    except requests.exceptions.SSLError:
        https_ok = False
        r = s.get(url, timeout=25, allow_redirects=True, verify=False)
    if url.startswith("https://") is False and r.url.startswith("https://") is False:
        # Try https directly to see whether it exists at all.
        try:
            s.get("https://" + urlparse(url).netloc, timeout=15)
        except requests.RequestException:
            https_ok = False
    http_redirects = None
    plain = "http://" + r.url.split("://", 1)[-1]
    try:
        h = s.get(plain, timeout=15, allow_redirects=False)
        http_redirects = h.status_code in (301, 302, 303, 307, 308) and \
            h.headers.get("Location", "").startswith("https://")
    except requests.RequestException:
        pass
    r.encoding = r.encoding or r.apparent_encoding
    page = Page(url=url, final_url=r.url, status=r.status_code, html="", soup=None, text="",
                headers=dict(r.headers), elapsed_ms=int(r.elapsed.total_seconds() * 1000),
                https_ok=https_ok, http_redirects=http_redirects)
    parse_into(page, r.text)
    return page


def parse_into(page: Page, html: str) -> None:
    """(Re)build soup, visible text, links and JSON-LD from an HTML string."""
    soup = BeautifulSoup(html, "lxml")
    jsonld: list[dict] = []
    for tag in soup.find_all("script", type="application/ld+json"):
        try:
            _flatten_jsonld(json.loads(tag.string or ""), jsonld)
        except (json.JSONDecodeError, TypeError):
            pass
    for t in soup(["script", "style", "noscript", "template"]):
        t.extract()
    text = re.sub(r"\s+", " ", soup.get_text(" ")).strip()
    soup = BeautifulSoup(html, "lxml")  # keep scripts for detection
    links = []
    for a in soup.find_all("a", href=True):
        label = " ".join(a.get_text(" ").split()) or a.get("aria-label", "") or a.get("title", "")
        links.append((urljoin(page.final_url, a["href"]), label))
    page.html, page.soup, page.text, page.links, page.jsonld = html, soup, text, links, jsonld


def detect_platform(p: Page) -> str:
    assets = [t.get("src") or t.get("href") or "" for t in p.soup.find_all(["script", "link", "img", "iframe"])]
    blob = " ".join(assets) + " " + p.host + " " + json.dumps(p.headers)
    for name, rx in PLATFORMS:
        if re.search(rx, blob, re.I):
            return name
    gen = p.soup.find("meta", attrs={"name": "generator"})
    return gen.get("content", "Custom")[:40] if gen else "Custom / unknown"


def schema_of(p: Page, *types) -> dict | None:
    for o in p.jsonld:
        t = o.get("@type")
        ts = t if isinstance(t, list) else [t]
        if any(x in types for x in ts):
            return o
    return None


BIZ_TYPES = ("Restaurant", "LocalBusiness", "FoodEstablishment", "CafeOrCoffeeShop", "Bakery",
             "BarOrPub", "FastFoodRestaurant", "IceCreamShop")


def _mk(num, title, group, weight):
    def make(status, detail, missing=""):
        return CheckResult(num, title, group, status, detail, missing if status != PASS else "", weight)
    return make


# ================================================================= the checklist
def run_checks(p: Page, r: Restaurant) -> list[CheckResult]:
    C = []
    text_l = p.text.lower()
    html_l = p.html.lower()
    rm = p.render.get("phone", {}) if p.render else {}
    rd = p.render.get("desktop", {}) if p.render else {}
    rendered = bool(rm) and "error" not in rm
    biz = schema_of(p, *BIZ_TYPES) or {}

    menu_links = p.links_matching(r"\bmenus?\b")
    pdf_menu = [h for h, t in menu_links if h.lower().split("?")[0].endswith(".pdf")]
    has_menu_section = bool(p.soup.find(id=re.compile("menu", re.I))) or bool(biz.get("hasMenu") or biz.get("menu"))
    has_hours = bool(re.search(DAY + r".{0,40}?(" + TIME + ")", p.text, re.I)) or bool(
        biz.get("openingHoursSpecification") or biz.get("openingHours")) or "open daily" in text_l or "open 7 days" in text_l
    has_address = bool(re.search(STREET, p.text, re.I)) or bool(biz.get("address"))
    order_links = [l for l in p.links if any(d in l[0].lower() for d in ORDER_DOMAINS)
                   or re.search(r"\border\b", l[1], re.I)
                   # a tap-to-call "Call ahead" / "Pre-order" button is how a cafe without online ordering takes orders
                   or (l[0].lower().startswith("tel:") and re.search(r"call ahead|pre-?order", l[1], re.I))]
    tel_links = [h for h, _ in p.links if h.lower().startswith("tel:")]
    map_links = [h for h, _ in p.links if any(d in h.lower() for d in MAP_DOMAINS)]
    map_embed = bool(re.search(r"google\.com/maps/embed|maps\.google\.com/maps\?.*output=embed", html_l))
    reserve_links = [h for h, _ in p.links if any(d in h.lower() for d in RESERVE_DOMAINS)]

    # 1 ---------------------------------------------------------------
    mk = _mk(1, "Answers the big questions in seconds", "Must-haves", 3)
    parts = {"menu": bool(menu_links or has_menu_section), "hours": has_hours,
             "address": has_address, "order/reserve": bool(order_links or reserve_links)}
    have = [k for k, v in parts.items() if v]
    lack = [k for k, v in parts.items() if not v]
    status = PASS if not lack else (WARN if len(lack) == 1 else FAIL)
    detail = "Found: " + (", ".join(have) or "none") + ("; missing: " + ", ".join(lack) if lack else "")
    if pdf_menu:
        detail += "; menu is a PDF"
        status = WARN if status == PASS else status
    C.append(mk(status, detail,
                "Homepage doesn't clearly show " + ", ".join(lack) if lack
                else "Menu is only a PDF download, which is painful on a phone"))

    # 2 ---------------------------------------------------------------
    mk = _mk(2, "Works well on phones", "Must-haves", 3)
    vp = p.soup.find("meta", attrs={"name": re.compile("^viewport$", re.I)})
    vp_ok = bool(vp and "width=device-width" in (vp.get("content") or "").lower())
    flash = bool(re.search(r"\.swf\b|shockwave", html_l))
    if rendered:
        issues = []
        if not vp_ok:
            issues.append("no mobile viewport tag")
        if rm.get("overflow_px", 0) > 8:
            issues.append(f"page is {rm['overflow_px']}px wider than the phone screen (sideways scrolling)")
        if rm.get("tiny_taps", 0) > max(5, rm.get("tap_targets", 0) * 0.3):
            issues.append(f"{rm['tiny_taps']} links/buttons too small to tap")
        if rm.get("median_font_px") and rm["median_font_px"] < 14:
            issues.append(f"text is tiny on phones ({rm['median_font_px']:.0f}px)")
        st = PASS if not issues else (FAIL if (not vp_ok or rm.get("overflow_px", 0) > 40) else WARN)
        C.append(mk(st, "Rendered at 390px phone + 1366px desktop. " + ("; ".join(issues) or "Looks fine at both sizes."),
                    "Phone problems: " + "; ".join(issues)))
    else:
        st = FAIL if (not vp_ok or flash) else WARN
        C.append(mk(st, ("Has mobile viewport tag" if vp_ok else "No mobile viewport tag") +
                    (" (not rendered in a browser; install Playwright for a real phone test)"),
                    "Isn't set up for phones (no mobile viewport): it shows a shrunken desktop page" if not vp_ok
                    else "Phone layout not verified"))

    # 3 ---------------------------------------------------------------
    mk = _mk(3, "Loads fast", "Must-haves", 3)
    imgs = p.soup.find_all("img")
    lazy = sum(1 for i in imgs if (i.get("loading") or "").lower() == "lazy" or i.get("data-src"))
    if rendered:
        load = rm.get("lcp_ms") or rm.get("load_ms") or 0
        mb = rm.get("bytes", 0) / 1e6
        big = rm.get("biggest_img", 0) / 1e3
        issues = []
        if load > 4000:
            issues.append(f"main content takes {load/1000:.1f}s to show on a phone")
        elif load > 2500:
            issues.append(f"main content shows at {load/1000:.1f}s (aim for under 2.5s)")
        if mb > 5:
            issues.append(f"page downloads {mb:.1f} MB")
        if big > 800:
            issues.append(f"one image is {big:.0f} KB (should be under ~300 KB)")
        if len(imgs) > 6 and lazy == 0:
            issues.append("images don't load as you scroll")
        st = PASS if not issues else (FAIL if (load > 4000 or mb > 8) else WARN)
        C.append(mk(st, f"Phone: largest content at {load/1000:.1f}s, {mb:.1f} MB total, biggest image {big:.0f} KB, "
                        f"{lazy}/{len(imgs)} images lazy-loaded" + ("; " + "; ".join(issues) if issues else ""),
                    "Slow: " + "; ".join(issues)))
    else:
        kb = len(p.html.encode()) / 1e3
        issues = []
        if p.elapsed_ms > 1500:
            issues.append(f"server took {p.elapsed_ms/1000:.1f}s to respond")
        if kb > 600:
            issues.append(f"HTML alone is {kb:.0f} KB")
        if len(imgs) > 6 and lazy == 0:
            issues.append("images don't load as you scroll")
        st = WARN if issues else PASS
        C.append(mk(st, f"Server response {p.elapsed_ms} ms, HTML {kb:.0f} KB, {lazy}/{len(imgs)} images lazy-loaded "
                        "(not rendered; install Playwright for real load times)",
                    "Slow: " + "; ".join(issues)))

    # 4 ---------------------------------------------------------------
    mk = _mk(4, "Clear call to action", "Must-haves", 3)
    cta_n = len(order_links) + len(tel_links) + len(map_links) + len(reserve_links)
    above = rm.get("cta_above_fold") if rendered else None
    if cta_n >= 2 and above is not False:
        st = PASS
    elif cta_n >= 1:
        st = WARN
    else:
        st = FAIL
    C.append(mk(st, f"{len(order_links)} order, {len(reserve_links)} reserve, {len(tel_links)} call, "
                    f"{len(map_links)} directions links" +
                    ("" if above is None else f"; CTA visible on phone without scrolling: {'yes' if above else 'no'}"),
                "No obvious 'Order Now' / 'Call' / 'Directions' button" if cta_n == 0 else
                "The main next step (Order / Call / Directions) isn't repeated or isn't visible on first screen"))

    # 5 ---------------------------------------------------------------
    mk = _mk(5, "Accurate, current information", "Must-haves", 3)
    issues, notes = [], []
    years = [int(y) for y in re.findall(r"(?:©|&copy;|copyright)\s*(?:\d{4}\s*[-–]\s*)?(\d{4})", p.html, re.I)]
    if years and max(years) < YEAR - 1:
        issues.append(f"footer says © {max(years)}, so the site looks abandoned")
    if re.search(r"covid|coronavirus|pandemic|curbside only", text_l):
        issues.append("still mentions COVID-era info")
    if re.search(r"coming soon|under construction|lorem ipsum", text_l):
        issues.append("has 'coming soon' / placeholder text")
    site_phones = {digits(m) for m in re.findall(r"\(?\d{3}\)?[\s.-]?\d{3}[\s.-]?\d{4}", p.text)} | \
                  {digits(t) for t in tel_links}
    site_phones.discard("")
    gphone = digits(r.google.get("phone", "") or r.phone)
    if gphone and site_phones and gphone not in site_phones:
        issues.append(f"phone on site doesn't match Google listing ({r.google.get('phone') or r.phone})")
    elif gphone and gphone in site_phones:
        notes.append("phone matches Google")
    lm = p.headers.get("Last-Modified")
    if lm:
        notes.append(f"last modified {lm[:16]}")
    st = WARN if issues else MANUAL
    C.append(mk(st, "; ".join(issues + notes) or "No red flags found; hours and menu still need a human spot-check",
                "Out-of-date info: " + "; ".join(issues)))

    # 6 ---------------------------------------------------------------
    mk = _mk(6, "Tap-to-call and one-tap directions", "Must-haves", 3)
    has_dir = bool(map_links)
    st = PASS if (tel_links and has_dir) else (WARN if (tel_links or has_dir or map_embed) else FAIL)
    lack = ([] if tel_links else ["tap-to-call"]) + ([] if has_dir else ["directions link"])
    C.append(mk(st, f"tel: links {len(tel_links)}, map links {len(map_links)}, map embed {'yes' if map_embed else 'no'}",
                "No " + " or ".join(lack) + " (phone number isn't tappable / no 'Get Directions')"))

    # 7 ---------------------------------------------------------------
    mk = _mk(7, "Secure (HTTPS)", "Must-haves", 3)
    on_https = p.final_url.startswith("https://") and p.https_ok
    mixed = len(re.findall(r'(?:src|href)=["\']http://(?!localhost)', p.html, re.I)) if on_https else 0
    if not on_https:
        C.append(mk(FAIL, "Site is served over plain http" + ("" if p.https_ok else " / certificate is broken"),
                    "No padlock: browsers show 'Not secure' and some warn visitors away"))
    elif p.http_redirects is False:
        C.append(mk(WARN, "HTTPS works but http:// doesn't redirect to it",
                    "http:// version doesn't redirect to the secure version"))
    elif mixed > 3:
        C.append(mk(WARN, f"HTTPS, but {mixed} resources load over http (mixed content)",
                    "Some images/scripts load insecurely (mixed content)"))
    else:
        C.append(mk(PASS, "HTTPS with a valid certificate" + (", http redirects" if p.http_redirects else "")))

    # 8 ---------------------------------------------------------------
    mk = _mk(8, "Own domain name", "Must-haves", 3)
    free = next((d for d in FREE_SUBDOMAINS if p.host.endswith(d)), None)
    if _is_directory(p.host):
        C.append(mk(FAIL, f"Domain: {p.host} belongs to a directory site, not to them",
                    f"Their page lives on {p.host}, a directory site's address they don't own or control"))
    else:
        C.append(mk(FAIL if free else PASS, f"Domain: {p.host}",
                    f"Uses a free {free} address instead of their own domain"))

    # 9 ---------------------------------------------------------------
    mk = _mk(9, "Great food photos", "Makes it good", 2)
    content_imgs = []
    for i in imgs:
        src = (i.get("src") or i.get("data-src") or "").lower()
        w = re.sub(r"\D", "", str(i.get("width") or "")) or "999"
        if not src or src.endswith(".svg") or "logo" in src or "icon" in src or int(w) < 120:
            continue
        content_imgs.append(src)
    bg = len(re.findall(r"background(-image)?\s*:\s*url\(", html_l))
    stock = bool(re.search(STOCK, html_l))
    n = len(content_imgs) + min(bg, 6)
    st = PASS if n >= 4 and not stock else (WARN if n >= 1 else FAIL)
    C.append(mk(st, f"{len(content_imgs)} photos + {bg} background images" + ("; stock photo source detected" if stock else "")
                + ". Quality needs an eye.",
                "Few or no food photos" if n < 4 else "Uses stock photos instead of their own food"))

    # 10 --------------------------------------------------------------
    mk = _mk(10, "Personality and story", "Makes it good", 2)
    about_link = p.links_matching(r"\b(about|our story|story|history|team)\b")
    story_words = re.findall(r"\b(our story|about us|family|founded|since (19|20)\d\d|grandm|chef|owner|tradition|"
                             r"recipe|born|grew up|journey|mission|passion|hometown|roots)\b", text_l)
    words = len(p.text.split())
    st = PASS if (about_link or len(story_words) >= 3) and words > 200 else (WARN if story_words or about_link else FAIL)
    C.append(mk(st, f"About link: {'yes' if about_link else 'no'}; {len(story_words)} story cues; {words} words on homepage",
                "No story: nothing about who they are or why they're different"))

    # 11 --------------------------------------------------------------
    mk = _mk(11, "Consistent branding", "Makes it good", 2)
    logo = bool(p.soup.find("img", attrs={"src": re.compile("logo", re.I)}) or
                p.soup.find("img", attrs={"alt": re.compile("logo", re.I)}) or
                p.soup.find(attrs={"class": re.compile("logo", re.I)}))
    favicon = bool(p.soup.find("link", rel=re.compile("icon", re.I)))
    fonts = bool(re.search(r"fonts\.googleapis|typekit|@font-face", html_l))
    st = PASS if logo and favicon else (WARN if logo or favicon else FAIL)
    C.append(mk(st, f"Logo {'yes' if logo else 'no'}, favicon {'yes' if favicon else 'no'}, custom fonts {'yes' if fonts else 'no'}."
                    " Match with storefront/Instagram needs an eye.",
                "Weak branding: " + ", ".join(x for x, ok in [("no logo", logo), ("no browser-tab icon", favicon)] if not ok)))

    # 12 --------------------------------------------------------------
    mk = _mk(12, "Social proof", "Makes it good", 2)
    reviews = bool(re.search(r"testimonial|reviews?\b|what (our )?(guests|customers) say|★|⭐|stars?\b|"
                             r"as (seen|featured) (in|on)|press|award|best of", text_l))
    agg = bool(biz.get("aggregateRating")) or bool(schema_of(p, "Review", "AggregateRating"))
    widget = bool(re.search(r"elfsight.*review|trustindex|reviewsonmywebsite|birdeye|podium|yelp.*widget", html_l))
    rating_txt = ""
    if r.google.get("rating"):
        rating_txt = f"Google {r.google['rating']}★ ({r.google.get('reviews', 0)} reviews)"
    if r.yelp.get("rating"):
        rating_txt += f"{'; ' if rating_txt else ''}Yelp {r.yelp['rating']}★ ({r.yelp.get('reviews', 0)})"
    shown = bool(re.search(r"\d\.\d\s*★.{0,60}?\d[\d,]*\s+(google\s+)?reviews", p.text, re.I))
    st = PASS if (reviews and (agg or widget or shown)) else (WARN if reviews else FAIL)
    miss = "Doesn't show off reviews or ratings"
    if rating_txt and st != PASS:
        miss += f" even though they have {rating_txt}"
    C.append(mk(st, f"Review text {'yes' if reviews else 'no'}, rating markup {'yes' if agg else 'no'}, review widget "
                    f"{'yes' if widget else 'no'}, rating shown {'yes' if shown else 'no'}" + (f". Listings: {rating_txt}" if rating_txt else ""), miss))

    # 13 --------------------------------------------------------------
    mk = _mk(13, "Easy to read", "Makes it good", 2)
    if rendered and rm.get("text_samples"):
        f = rm.get("median_font_px") or 0
        lc, ns = rm.get("low_contrast", 0), rm.get("text_samples", 1)
        issues = []
        if f < 15:
            issues.append(f"body text is {f:.0f}px on phones (16px is the norm)")
        if lc / ns > 0.2:
            issues.append(f"{lc}/{ns} text blocks have low contrast")
        st = PASS if not issues else (FAIL if f < 13 or lc / ns > 0.5 else WARN)
        C.append(mk(st, f"Median text {f:.0f}px on phone; {lc}/{ns} blocks below 4.5:1 contrast",
                    "Hard to read: " + "; ".join(issues)))
    else:
        tiny = re.findall(r"font-size\s*:\s*(\d{1,2})px", html_l)
        small = [int(t) for t in tiny if int(t) < 12]
        h = bool(p.soup.find(["h1", "h2"]))
        st = WARN if (small and len(small) > 5) or not h else MANUAL
        C.append(mk(st, f"Headings {'yes' if h else 'no'}; {len(small)} tiny font sizes in CSS (not rendered)",
                    "Hard to read: tiny text / no clear headings"))

    # 14 --------------------------------------------------------------
    mk = _mk(14, "Simple navigation", "Makes it good", 2)
    nav = p.soup.find("nav") or p.soup.find("header") or p.soup.find(attrs={"role": "navigation"})
    nav_links = nav.find_all("a", href=True) if nav else []
    n = len({a["href"] for a in nav_links})
    if flash:
        st = FAIL
    elif nav and 2 <= n <= 10:
        st = PASS
    elif nav:
        st = WARN
    else:
        st = WARN if len(p.links) > 3 else FAIL
    C.append(mk(st, f"Navigation menu: {'yes' if nav else 'no'}, {n} links",
                "No clear menu bar" if not nav else f"Navigation is cluttered ({n} links)"))

    # 15 --------------------------------------------------------------
    mk = _mk(15, "Findable on Google (SEO)", "Behind the scenes", 1.5)
    title = (p.soup.title.string or "").strip() if p.soup.title and p.soup.title.string else ""
    desc = p.soup.find("meta", attrs={"name": re.compile("^description$", re.I)})
    desc = (desc.get("content") or "").strip() if desc else ""
    h1 = p.soup.find("h1")
    og = bool(p.soup.find("meta", property="og:image"))
    robots = p.soup.find("meta", attrs={"name": re.compile("^robots$", re.I)})
    noindex = bool(robots and "noindex" in (robots.get("content") or "").lower())
    items = {"title": bool(title) and title.lower() not in ("home", "untitled", "welcome"),
             "description": len(desc) > 30, "h1 heading": bool(h1),
             "restaurant schema (hours/address for Google)": bool(biz), "share image": og}
    lack = [k for k, v in items.items() if not v]
    st = FAIL if noindex or not items["title"] or len(lack) >= 3 else (WARN if lack else PASS)
    C.append(mk(st, f"Title: {title[:60]!r}; " + ("missing: " + ", ".join(lack) if lack else "all basics present")
                + ("; page is set to NOINDEX" if noindex else ""),
                ("Hidden from Google (noindex)! " if noindex else "") + "Missing SEO basics: " + ", ".join(lack)))

    # 16 --------------------------------------------------------------
    mk = _mk(16, "Accessible", "Behind the scenes", 1.5)
    lang = bool(p.soup.html and p.soup.html.get("lang"))
    with_alt = sum(1 for i in imgs if i.get("alt") is not None and (i.get("alt").strip() or i.get("role") == "presentation"))
    alt_pct = (with_alt / len(imgs) * 100) if imgs else 100
    empty_links = sum(1 for a in p.soup.find_all("a", href=True)
                      if not a.get_text(strip=True) and not a.get("aria-label") and not a.find("img", alt=True))
    motion = "prefers-reduced-motion" in html_l
    issues = []
    if not lang:
        issues.append("no page language")
    if alt_pct < 80:
        issues.append(f"only {alt_pct:.0f}% of images have descriptions")
    if empty_links > 3:
        issues.append(f"{empty_links} links with no readable label")
    st = PASS if not issues else (FAIL if alt_pct < 40 else WARN)
    C.append(mk(st, f"lang {'yes' if lang else 'no'}, alt text on {with_alt}/{len(imgs)} images, {empty_links} unlabeled links, "
                    f"reduced-motion {'yes' if motion else 'no'} (automated basics only)",
                "Accessibility gaps: " + "; ".join(issues)))

    # 17 --------------------------------------------------------------
    mk = _mk(17, "Easy to update", "Behind the scenes", 0)
    C.append(mk(MANUAL, f"Built with: {detect_platform(p)}. Ask the owner who updates it and how."))

    # 18 --------------------------------------------------------------
    mk = _mk(18, "Reliable hosting", "Behind the scenes", 1.5)
    parked = bool(re.search(r"domain (is )?for sale|buy this domain|parked free|this domain (has )?expired|"
                            r"account (has been )?suspended|godaddy\.com/park|sedoparking", text_l))
    if p.status >= 400 or parked:
        C.append(mk(FAIL, f"HTTP {p.status}" + ("; looks like a parked/expired domain" if parked else ""),
                    "Site is down, expired or parked"))
    elif p.elapsed_ms > 2500:
        C.append(mk(WARN, f"Up, but the server took {p.elapsed_ms/1000:.1f}s to answer", "Slow, unreliable hosting"))
    else:
        C.append(mk(PASS, f"HTTP {p.status}, server answered in {p.elapsed_ms} ms"))

    # 19 --------------------------------------------------------------
    mk = _mk(19, "Links to everything else", "Behind the scenes", 1.5)
    found = []
    for label, dom in SOCIAL.items():
        doms = dom if isinstance(dom, tuple) else (dom,)
        if any(any(d in h.lower() for d in doms) for h, _ in p.links):
            found.append(label)
    if order_links:
        found.append("ordering")
    if re.search(r"catering", text_l):
        found.append("catering")
    socials = [f for f in found if f in SOCIAL]
    st = PASS if len(socials) >= 2 and "ordering" in found else (WARN if found else FAIL)
    need = [x for x in ["instagram", "facebook", "ordering"] if x not in found]
    C.append(mk(st, "Links to: " + (", ".join(found) or "nothing"), "Missing links to " + ", ".join(need)))

    # 20 --------------------------------------------------------------
    mk = _mk(20, "Catering or contact form", "Nice-to-haves", 0.5)
    forms = p.soup.find_all("form")
    contact_form = any(f.find("textarea") for f in forms) or bool(re.search(r"jotform|typeform|wufoo|formspree|"
                                                                        r"google\.com/forms|hsforms|wpcf7", html_l))
    contact_link = p.links_matching(r"\b(contact|catering|events|private party|inquir)")
    st = PASS if contact_form else (WARN if contact_link else FAIL)
    C.append(mk(st, f"Form on page: {'yes' if contact_form else 'no'}; contact/catering link: {'yes' if contact_link else 'no'}",
                "No catering/contact form on the site"))

    # 21 --------------------------------------------------------------
    mk = _mk(21, "Email or text sign-up", "Nice-to-haves", 0.5)
    email_input = any(f.find("input", attrs={"type": "email"}) and not f.find("textarea") for f in forms)
    sign = bool(re.search(SIGNUP, html_l))
    C.append(mk(PASS if (email_input or sign) else FAIL,
                f"Email field: {'yes' if email_input else 'no'}; sign-up tool/text: {'yes' if sign else 'no'}",
                "No email/text sign-up to bring customers back for specials"))

    # 22 --------------------------------------------------------------
    mk = _mk(22, "Live Instagram feed", "Nice-to-haves", 0.5)
    ig = bool(re.search(IG_FEED, html_l))
    C.append(mk(PASS if ig else FAIL, f"Instagram feed widget: {'yes' if ig else 'no'}",
                "No live Instagram feed, so photos go stale"))

    # 23 --------------------------------------------------------------
    mk = _mk(23, "Analytics", "Nice-to-haves", 0.5)
    found_a = [k for k, rx in ANALYTICS.items() if re.search(rx, p.html, re.I)]
    plat = detect_platform(p)
    if found_a:
        C.append(mk(PASS, "Found: " + ", ".join(found_a)))
    elif plat in ("Wix", "Squarespace", "Shopify", "GoDaddy Builder", "Square Online"):
        C.append(mk(WARN, f"No tracking script, but {plat} has built-in stats", "Probably not tracking visits / order clicks"))
    else:
        C.append(mk(FAIL, "No analytics found", "No visitor analytics: owner can't see visits or 'Order' clicks"))
    return C


def no_site_checks(reason: str) -> list[CheckResult]:
    from .checklist import CHECKLIST
    return [CheckResult(n, t, g, FAIL if w else MANUAL, reason, (reason if reason.startswith("'Website'") else "No website at all") if n == 1 else "", w)
            for n, t, g, w in CHECKLIST]


# ================================================================= listings
def listing_checks(r: Restaurant, site_host: str = "") -> list[CheckResult]:
    out = []
    g = r.google
    if g:
        mk = _mk(101, "Google Business Profile", "Listings", 1)
        issues = []
        gw = g.get("website", "")
        if not gw:
            issues.append("no website on Google profile")
        elif classify_url(gw)[0] != "has_site":
            issues.append(f"Google profile's website button goes to {classify_url(gw)[1]}, not a real site")
        elif site_host and classify_url(gw)[1] != classify_url("https://" + site_host)[1]:
            issues.append(f"Google profile links to {classify_url(gw)[1]}, a different site than {site_host}")
        if not g.get("hours"):
            issues.append("no hours on Google")
        if g.get("photo_count", 0) < 5:
            issues.append("few photos on Google")
        st = PASS if not issues else WARN
        rating = f"{g.get('rating') or '-'}★, {g.get('reviews', 0)} reviews"
        out.append(CheckResult(101, "Google Business Profile", "Listings", st,
                               f"{rating}; " + ("; ".join(issues) or "hours and photos present"),
                               "Google profile: " + "; ".join(issues) if issues else "", 1))
    y = r.yelp
    if y:
        issues = []
        if y.get("is_claimed") is False:
            issues.append("Yelp page is unclaimed")
        if y.get("has_hours") is False:
            issues.append("no hours on Yelp")
        st = PASS if not issues else WARN
        out.append(CheckResult(102, "Yelp page", "Listings", st,
                               f"{y.get('rating') or '-'}★, {y.get('reviews', 0)} reviews" +
                               ("; " + "; ".join(issues) if issues else ""),
                               "Yelp: " + "; ".join(issues) if issues else "", 1))
    if g and y and digits(g.get("phone", "")) and digits(y.get("phone", "")) and \
            digits(g["phone"]) != digits(y["phone"]):
        out.append(CheckResult(103, "Listings agree", "Listings", WARN,
                               f"Google phone {g['phone']} vs Yelp {y['phone']}",
                               "Google and Yelp show different phone numbers", 1))
    return out


# ================================================================= scoring
def score(a: Audit) -> None:
    tot = got = 0.0
    for c in a.checks:
        if c.status == MANUAL or not c.weight:
            continue
        tot += c.weight
        got += c.weight * {PASS: 1, WARN: 0.5, FAIL: 0}[c.status]
    a.site_score = round(100 * got / tot) if tot else 0
    # Opportunity: how badly the site needs work, nudged up for busy, well-rated places
    # (they get traffic and can afford you) and for messy listings.
    reviews = max(a.restaurant.google.get("reviews") or 0, a.restaurant.yelp.get("reviews") or 0)
    rating = a.restaurant.google.get("rating") or a.restaurant.yelp.get("rating") or 0
    busy = min(reviews, 1000) / 1000 * 12 + (6 if rating >= 4.3 else 3 if rating >= 4.0 else 0)
    listing = sum(2 for c in a.listing_checks if c.status != PASS)
    unsure = 15 if a.no_site_confidence == "verify" else 0  # might just be a network blip
    if a.site_status == "directory_site" or (a.site_url and classify_url(a.site_url)[0] == "directory_site"):
        # Graded, but it isn't theirs: as good a lead as having no site, a bit less if the page is decent.
        a.opportunity = max(0, min(100, round(80 - a.site_score * 0.15 + busy + listing)))
    else:
        a.opportunity = max(0, min(100, round((100 - a.site_score) * 0.8 + busy + listing - unsure)))


def no_site_pitch(a: Audit) -> list[str]:
    """Talking points for a restaurant without a real website, built from what they DO have."""
    r, st = a.restaurant, a.site_status
    host = classify_url(r.website)[1]
    g, y = r.google, r.yelp
    reviews = max(g.get("reviews") or 0, y.get("reviews") or 0)
    rating = g.get("rating") or y.get("rating")
    out = []
    if st == "no_site":
        out.append("No website at all: anyone who searches for them only gets a map listing, with no menu, "
                   "story or 'Order Now' button they control")
    elif st == "social_only":
        out.append(f"Their only 'website' is a {host} page: many people can't browse it without logging in, "
                   "it looks unofficial, and they don't own it")
    elif st == "directory_site":
        out.append(f"The only 'website' search shows for them is a {host} page: a directory site that writes pages "
                   "about restaurants. They don't run it, can't fix what it says, and it has no menu, story or "
                   "ordering of their own")
    elif st == "ordering_only":
        out.append(f"Their 'website' is a {host} ordering page: they pay commission on every order and the "
                   "platform keeps the customer relationship, with no story, photos or catering info of their own")
    elif st == "down":
        out.append(f"Their website ({r.website}) doesn't load ({a.error}): customers clicking it from Google hit an error")
    elif st == "parked":
        out.append(f"Their web address ({r.website}) has expired or is parked: Google sends customers to a dead page")
    if rating and reviews >= 50:
        out.append(f"Strong reputation ({rating}★ from {reviews} reviews) but nowhere of their own to send those customers")
    if g and not g.get("hours"):
        out.append("No hours on their Google listing either")
    if st in ("no_site", "social_only", "ordering_only"):
        out.append("Missing every must-have from the checklist: menu page, tap-to-call, directions, "
                   "own domain, photos, Google-readable hours")
    return out


def _finish_no_site(a: Audit, status: str, reason: str) -> Audit:
    r = a.restaurant
    a.site_status = status
    a.error = reason
    # How sure are we there's no site? Google is the source most owners keep up to date.
    if status in ("no_site", "social_only", "ordering_only"):
        a.no_site_confidence = "high" if r.google else "check"
    elif status == "down" and "unreachable" in reason:
        a.no_site_confidence = "verify"  # could be our network, not their site
    a.checks = no_site_checks(reason)
    a.listing_checks = listing_checks(r)
    a.pitch = no_site_pitch(a)
    score(a)
    return a


def _finish_blocked(a: Audit, status: int) -> Audit:
    from .checklist import CHECKLIST
    a.site_status = "blocked"
    a.error = f"site blocked the scanner (HTTP {status})"
    a.checks = [CheckResult(n, t, g, MANUAL, "Couldn't check: the site blocks automated visits", "", w)
                for n, t, g, w in CHECKLIST]
    a.listing_checks = listing_checks(a.restaurant)
    a.pitch = ["Couldn't check this site automatically (it blocks bots). Open it on your phone and grade it by hand"]
    a.site_score = 0
    a.opportunity = 0
    return a


def audit(r: Restaurant, renderer=None, slug="site", skip_franchise: bool = False) -> Audit:
    a = Audit(restaurant=r, site_url=r.website)
    # If Google lists only a Facebook page but OSM knows a real site, prefer the real one.
    alt = r.google.get("website") if r.google else ""
    if classify_url(r.website)[0] != "has_site" and alt and classify_url(alt)[0] == "has_site":
        r.website = alt
    status, host = classify_url(r.website)
    if status not in ("has_site", "directory_site"):
        return _finish_no_site(a, status, "No website listed anywhere" if status == "no_site"
                               else f"'Website' is just a {host} page")
    try:
        p = fetch(r.website)
    except requests.RequestException as e:
        return _finish_no_site(a, "down", f"site unreachable: {type(e).__name__}")
    # A bot wall or rate limit: respect it. Don't retry or try to get around it; flag it for a human.
    blocked = looks_blocked(p.status, p.html)
    if not blocked and (p.status >= 500 or p.status in (404, 410)):
        return _finish_no_site(a, "down", f"site returns HTTP {p.status}")
    a.final_url = p.final_url
    a.platform = detect_platform(p)
    if blocked:
        return _finish_blocked(a, p.status)
    a.reachable = p.status < 400
    if status == "directory_site":
        if blocked:   # can't read it: treat it like any other page they don't own
            return _finish_no_site(a, "directory_site", f"'Website' is just a {host} page")
    else:
        a.franchise = page_franchise_reason(p.text, p.links, r.address)
    if a.franchise and skip_franchise:
        return a  # not a lead: skip the slow browser checks
    if renderer and renderer.available:
        p.render = renderer.measure(p.final_url, slug)
    if p.render:
        a.rendered = "error" not in p.render.get("phone", {"error": 1})
        dom = p.render.get("desktop", {}).pop("html", None)
        if dom:
            raw_ld = p.jsonld
            parse_into(p, dom)
            if not p.jsonld:
                p.jsonld = raw_ld
        a.screenshots = {k: v.get("screenshot") for k, v in p.render.items() if v.get("screenshot")}
    a.checks = run_checks(p, r)
    a.listing_checks = listing_checks(r, p.host)
    if any(c.num == 18 and c.status == FAIL and "parked" in c.detail for c in a.checks):
        return _finish_no_site(a, "parked", "domain is parked / expired")
    score(a)
    if status == "directory_site":
        # Graded like a real site so you can see how weak it is, but it isn't theirs.
        a.site_status = "directory_site"
        a.error = f"'Website' is a {host} directory page"
        a.no_site_confidence = "high" if r.google else "check"
        a.pitch = no_site_pitch(a)
    return a
