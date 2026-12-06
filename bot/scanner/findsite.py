"""Look for a restaurant's own website even when Google, Yelp and OpenStreetMap don't list one.

Two ways, both checked against the restaurant itself before anything counts:
  1. Likely web addresses (free): kazumori.com, kazu-mori.com, kazumoriarcadia.com, ...
  2. A web search (optional): Brave Search API, if BRAVE_SEARCH_API_KEY is set in Settings.
A page only counts as theirs if it shows their name AND their phone number or street address.

Third-party directory pages (hey-restaurants.com, restaurantji, restaurantguru, menupages, yelp...) are
never treated as their site. They're reported separately: "search shows pages they don't control"
is a pitch point in itself."""
from __future__ import annotations

import os
import re
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlparse

import requests
from bs4 import BeautifulSoup

from .discover import digits

UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36"

# Sites that publish pages about restaurants without being run by them.
DIRECTORY_HOSTS = ("hey-restaurants.com", "restaurantji.com", "restaurantguru.com", "menupages.com", "allmenus.com",
                   "sirved.com", "zmenu.com", "menuism.com", "yellowpages.com", "yelp.com", "tripadvisor.com",
                   "mapquest.com", "foursquare.com", "opentable.com", "grubhub.com", "doordash.com", "ubereats.com",
                   "postmates.com", "seamless.com", "facebook.com", "instagram.com", "tiktok.com", "x.com", "twitter.com",
                   "google.com", "apple.com", "bing.com", "waze.com", "poi.place", "chamberofcommerce.com", "manta.com",
                   "bizapedia.com", "groupon.com", "infatuation.com", "eater.com", "timeout.com", "la.eater.com",
                   "beyondmenu.com", "menufy.com", "chownow.com", "toasttab.com", "order.online", "slicelife.com",
                   "restaurantmenu", "menu.com", "menuwithprice.com", "top-rated.online", "wheree.com", "cylex",
                   "hotfrog.com", "nextdoor.com", "linkedin.com", "youtube.com", "wikipedia.org", "zomato.com",
                   "happycow.net", "wanderlog.com", "reddit.com", "pinterest.com", "xiaohongshu.com", "dianping.com",
                   "restaurants.com", "menupix.com", "openmenu.com", "seemenu.com", "restaurantclicks.com",
                   "local.yahoo.com", "superpages.com", "citysearch.com", "birdeye.com", "yably.com", "storeboard.com",
                   "allbiz.com", "find-open.com", "weeblyte.com", "restaurantnetwork.com", "usarestaurants.info", "restaurantsnapshot.com", "menuandprice.com")
GENERIC = {"restaurant", "restaurants", "the", "and", "cafe", "kitchen", "grill", "bar", "house", "food", "bistro",
           "express", "inc", "llc", "co", "of", "a", "at", "in", "eatery", "shop", "bakery", "noodle", "noodles", "sushi",
           "taco", "tacos", "pizza", "bbq", "thai", "chinese", "japanese", "korean", "mexican", "indian", "tea", "coffee"}


# Auto-made "websites": one subdomain per restaurant on a generic restaurant domain,
# e.g. kazu-mori.hey-restaurants.com, ajisenramentemplecity.restaurants-us.com.
GENERIC_HOST_RX = re.compile(r"^[^.]+\.(?:(?:hey|top|best|local|find|my|the|all|us|usa)-?)?"
                             r"(?:restaurants?|menus?|eateries|dining|foods?)(?:-?(?:[a-z]{2}|usa|online|guide|near|hub|info|list|world))?\.[a-z.]+$")
# What a directory page says that the restaurant's own site never would.
DIRECTORY_TEXT_RX = re.compile(r"claim (this|your) (business|listing|restaurant)|is this your (business|restaurant)|"
                               r"find (top|the best) restaurants near you|restaurants near (me|you)|"
                               r"information (on this page )?may not be (accurate|up to date)|not affiliated with|"
                               r"we are not the (owner|restaurant)|suggest an edit|nearby restaurants|similar restaurants|"
                               r"people also (viewed|search)", re.I)


def is_directory(url: str) -> bool:
    h = urlparse(url if "//" in url else "//" + url).netloc.lower().removeprefix("www.")
    return any(d in h for d in DIRECTORY_HOSTS) or bool(GENERIC_HOST_RX.match(h))


def directory_text(text: str) -> str:
    m = DIRECTORY_TEXT_RX.search(text or "")
    return m.group(0) if m else ""


def core_name(name: str) -> str:
    """'Kazu Mori Inside H Mart' -> 'kazu mori';  'Lady M Cake Boutique - Arcadia' -> 'lady m cake boutique'."""
    n = unicodedata.normalize("NFKD", name)
    n = re.split(r"\s[-|–—:]\s|\(|（|\binside\b|\bat\b(?=\s+[A-Z])|\blocated\b", n, maxsplit=1, flags=re.I)[0]
    n = n.encode("ascii", "ignore").decode().lower().replace("&", " and ")
    return " ".join(re.sub(r"[^a-z0-9 ]", " ", n).split())


def candidates(name: str, city: str) -> list[str]:
    words = core_name(name).split()
    if not words:
        return []
    sig = [w for w in words if w not in GENERIC] or words
    bases = {"".join(words), "-".join(words), "".join(sig)}
    c = re.sub(r"[^a-z]", "", (city or "").lower())
    if c:
        bases |= {"".join(words) + c, "".join(sig) + c}
    bases |= {"".join(words) + s for s in ("restaurant", "la", "ca")}
    bases = {b for b in bases if 4 <= len(b) <= 40}
    return [f"https://{b}.{tld}/" for b in sorted(bases, key=len) for tld in ("com", "net", "us")]


def _page_text(s: requests.Session, url: str, timeout=8) -> tuple[str, str]:
    try:
        r = s.get(url, timeout=timeout, allow_redirects=True)
    except requests.RequestException:
        return "", ""
    if r.status_code >= 400 or "text/html" not in r.headers.get("Content-Type", ""):
        return "", ""
    soup = BeautifulSoup(r.text[:600_000], "lxml")
    for t in soup(["script", "style", "noscript"]):
        t.decompose()
    links = " ".join(a.get("href", "") for a in soup.find_all("a", href=True))
    return r.url, " ".join(soup.get_text(" ").split()) + " " + links


def matches(text: str, name: str, phone: str, address: str, host: str = "") -> str:
    """Why this page is theirs ('' if it isn't): their name plus their phone or street address."""
    low = text.lower()
    words = core_name(name).split()
    sig = [w for w in words if w not in GENERIC and len(w) > 1] or words
    if not sig or not all(w in low for w in sig):
        return ""
    page_digits = re.sub(r"\D", "", text)
    ph = digits(phone)[-10:] if phone else ""
    if ph and len(ph) >= 10 and ph in page_digits:
        return "shows their name and phone number"
    m = re.match(r"\s*(\d+)\s+(?:[NSEW]\.?\s+)?([A-Za-z]+)", address or "")
    if m and re.search(rf"\b{m.group(1)}\s+(?:[NSEW]\.?\s+)?{re.escape(m.group(2))}", text, re.I):
        return "shows their name and street address"
    dom = host.lower().removeprefix("www.")
    if dom and re.search(rf"[\w.+-]+@(?:[\w-]+\.)*{re.escape(dom)}\b", text, re.I):
        return f"shows their name and an email address at {dom}"
    return ""


def brave_search(query: str, key: str) -> list[dict]:
    try:
        r = requests.get("https://api.search.brave.com/res/v1/web/search", params={"q": query, "count": 10, "country": "us"},
                         headers={"X-Subscription-Token": key, "Accept": "application/json"}, timeout=15)
        if r.status_code != 200:
            return []
        return [{"url": x.get("url", ""), "title": x.get("title", ""), "description": x.get("description", ""),
                 "extra_snippets": x.get("extra_snippets") or []} for x in (r.json().get("web") or {}).get("results", [])]
    except (requests.RequestException, ValueError):
        return []


def find_own_site(name: str, phone: str, address: str, city: str, skip: set[str] | None = None) -> dict:
    """{"url", "how", "why"} for their own site, plus "directories" (third-party pages seen) and "searched"."""
    s = requests.Session()
    s.headers.update({"User-Agent": UA, "Accept-Language": "en-US,en;q=0.9"})
    skip = skip or set()
    out: dict = {"url": "", "how": "", "why": "", "directories": [], "searched": []}

    def check(url):
        final, text = _page_text(s, url)
        if len(text) < 400 and url.startswith("https://"):   # some small sites only work over http
            final, text = _page_text(s, "http://" + url[8:])
        if not text or is_directory(final or url) or directory_text(text):
            return None   # copies their phone/address too, but they don't run it
        why = matches(text, name, phone, address, urlparse(final or url).netloc)
        return (final or url, why) if why else None

    # 1) Likely web addresses
    cands = [u for u in candidates(name, city) if urlparse(u).netloc not in skip]
    out["searched"].append(f"tried {len(cands)} likely web addresses")
    with ThreadPoolExecutor(6) as ex:
        for res in ex.map(check, cands):
            if res:
                out.update(url=res[0], how="guessed web address", why=res[1])
                return out

    # 2) Web search (optional)
    key = os.environ.get("BRAVE_SEARCH_API_KEY", "").strip()
    if not key:
        out["searched"].append("no web search (add a Brave Search key in Settings to search the web too)")
        return out
    q = f'"{core_name(name)}" {city}'.strip()
    results = brave_search(q, key) + brave_search(f"{core_name(name)} {(address or '').split(',')[0]}", key)
    out["searched"].append(f"searched the web for {q}")
    seen = set()
    for res in results:
        u = res["url"]
        h = urlparse(u).netloc.lower()
        if not u or h in seen:
            continue
        seen.add(h)
        if is_directory(u):
            if core_name(name).split()[0] in (res["title"] + u).lower() and len(out["directories"]) < 6:
                out["directories"].append({"url": u, "host": h.removeprefix("www.")})
            continue
        got = check(u)
        if got:
            out.update(url=got[0], how="web search", why=got[1])
            return out
    return out
