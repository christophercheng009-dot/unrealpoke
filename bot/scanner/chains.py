"""Spot chains and franchises, which won't hire a local web designer."""
from __future__ import annotations

import re
from collections import Counter
from urllib.parse import urlparse

from .models import Restaurant

KNOWN = r"""mcdonald's|starbucks|subway|chipotle|panda express|in-n-out|taco bell|burger king|wendy's|kfc|
popeyes|chick-fil-a|jack in the box|carl's jr|del taco|el pollo loco|domino's|pizza hut|papa john's|little caesars|
dunkin|panera|jamba|wingstop|raising cane's|five guys|shake shack|the habit|sonic|arby's|dairy queen|baskin|
cold stone|yogurtland|pinkberry|jersey mike's|jimmy john's|firehouse subs|quiznos|blaze pizza|mod pizza|pieology|
olive garden|red lobster|applebee's|chili's|ihop|denny's|black bear diner|cheesecake factory|p\.?f\.? chang's|
bj's restaurant|buffalo wild wings|outback|texas roadhouse|red robin|tgi friday|marie callender|coco's|norms|
panda inn|pick up stix|yoshinoya|l&l hawaiian|ono hawaiian|waba grill|flame broiler|sweetgreen|cava|tender greens|
mendocino farms|veggie grill|lemonade|urban plates|habit burger|wahoo's|rubio's|chronic tacos|poki bowl|pokeworks|
sharetea|kung fu tea|gong cha|tastea|boba guys|7 leaves|ding tea|chatime|tiger sugar|happy lemon|coco fresh|
din tai fung|california pizza kitchen|haidilao|hai di lao|cpk|potato corner|kee wah|marugame|85°c|85c bakery|paris baguette|
tous les jours|boiling point|kura sushi|kura revolving|sushiro|genki sushi|
krispy kreme|cinnabon|auntie anne's|wetzel's|hot dog on a stick|philz|peet's|coffee bean|dutch bros|
the coffee bean|nothing bundt|crumbl|insomnia cookies|smoothie king|tropical smoothie|7-eleven|costco|target|
ralphs|vons|albertsons|whole foods|trader joe|sprouts|99 ranch|h mart|hmart|mitsuwa|jinya|ippudo|ichiran|
gen korean|halal guys|nando's|portillo's|wienerschnitzel|church's|el super|super a|stater bros|
qdoba|del frisco|ruth's chris|morton's|fogo de ch|texas de brazil|benihana|gyu-kaku|gyu kaku|kpot|
dave's hot chicken|bonchon|bb\.?q chicken|kyochon|pelicana|mad for chicken|cupbop|jollibee|max's (restaurant|of manila)|
chowking|red ribbon|lee's sandwiches|everytable|poquito mas|pollo campero|original tommy|tommy's (original|world famous)|
blue bottle|verve coffee|intelligentsia|la colombe|alfred coffee|urth caff|tim hortons|caribou coffee|
menchie's|16 handles|somisomi|afters ice cream|salt & straw|handel's|rita's|sprinkles|mochinut|beard papa|
lollicup|tea station|ten ren|tapioca express|yi fang|yifang|the alley|xing fu tang|machi machi|heytea|chun yang|
wushiland|presotea|sunright|molly tea|chagee|mr\.? wish|omomo|nayuki|tp tea|bober tea|vivi bubble|möge tee|moge tee|
it's boba time|boba time|chicha san chen|teaspoon|cha for tea|meet fresh|sweethoney|lady m|uncle tetsu|cruncheese|
t-swirl|sul & beans|ramen nagi|mo-mo-paradise|momo paradise|bafang|santouka|ajisen|kitakata ramen ban nai|hokkaido ramen santouka|yoshinoya|coco ichibanya|pepper lunch|gyu-kaku|gyukaku|shabu-shabu house|tasty pot|boiling point|chubby cattle|haidilao|little sheep|xiaolongkan|meet fresh|tim ho wan|din tai fung|tsujita|killer noodle|rakkan|
coco ichibanya|curry house|yoshiharu|little sheep|liuyishou|xiaolongkan|tasty pot|101 noodle express|
kang ho dong|tai er|baekjeong|charleys|chevron|extramile|shell|arco|ampm|am/pm|mobil|circle k|cvs|walgreens|rite aid|
chuck e\.? cheese|dave & buster|round1|main event|top golf|topgolf|pho hoa|jamba juice|robeks|nekter|
pressed juicery|playa bowls|vitality bowls|everbowl|mixt|cocohodo|kft|ding dong|wanpo|happy lamb|
hot pot hero|99 chicken|stonemill|ikea|bristol farms|gelson|smart & final|food 4 less|cardenas|northgate|
the original pancake|eggs n things|snooze|first watch|broken yolk|kitchen united|cloud kitchen"""
# Anchored to the start of the name so "Matt Denny's" isn't mistaken for "Denny's".
KNOWN_RX = re.compile(r"^(the\s+)?(" + "|".join(x.strip() for x in KNOWN.replace("\n", "").split("|") if x.strip()) + r")\b", re.I)
# Store-locator style URLs: brand.com/locations/arcadia, /store/1234, /restaurants/ca/...
LOCATOR_RX = re.compile(r"/(locations?|stores?|store-locator|restaurants?|find-us|ca|us)/[^/]+", re.I)


# The US arm of an overseas brand: ramennagiusa.com, uncletetsu-us.com
USA_HOST_RX = re.compile(r"(usa|-us)\.[a-z]+$", re.I)
SOCIAL_OR_ORDER = ("facebook", "instagram", "doordash", "toasttab", "square", "yelp", "linktr", "google", "clover",
                   "order.online", "ubereats", "grubhub", "skytab", "mealkeyway", "kwickmenu", "poi.place", "tiktok")


def _city(address: str) -> str:
    """'651 W Duarte Rd, Arcadia, CA 91007, USA' -> 'arcadia'."""
    parts = [x.strip() for x in (address or "").split(",")]
    return parts[-3].lower() if len(parts) >= 3 else ""


def chain_reason(r: Restaurant, domain_counts: Counter | None = None) -> str:
    """Why this looks like a chain or franchise, from its name and website address alone ('' if it doesn't)."""
    if KNOWN_RX.search(r.name.strip()):
        return "known chain or franchise brand"
    if r.website:
        u = urlparse(r.website if "//" in r.website else "//" + r.website)
        host = u.netloc.lower().removeprefix("www.")
        if any(x in host for x in SOCIAL_OR_ORDER):
            return ""
        if domain_counts and domain_counts.get(host, 0) >= 2:
            return f"shares website {host} with other locations"
        if LOCATOR_RX.search(u.path or ""):
            return "website is a store-locator page"
        if re.search(r"/(station-finder|store-finder|find-a-store|menu/[^/]+-mall)", u.path or "", re.I):
            return "website is a store-finder page"
        if re.search(r"(^|\.)(hilton|marriott|hyatt|sheraton|ihg|westin|doubletree|hamptoninn|embassysuites|radisson|wyndham)\.com$", host):
            return "restaurant inside a hotel chain"
        city = _city(r.address)
        path = (u.path or "").lower()
        if (city and len(city) > 3 and re.match(r"/(locations?|stores?|project|restaurants?|branch(es)?|shops?)/", path)
                and re.sub(r"\W", "", city) in re.sub(r"\W", "", path)):
            return f"Google links to the {city.title()} page of a multi-location brand site"
        if USA_HOST_RX.search(host):
            return f"{host} is the US site of a larger brand"
    return ""


FRANCHISE_TEXT = re.compile(
    r"franchis(e|ing) (opportunit\w*|inquir\w*|info\w*)|own an? [\w' -]{0,30}franchise|become a franchisee|"
    r"\b\d{2,}\+? (locations|stores|restaurants|shops) (nationwide|worldwide|across|in \d+)|"
    r"locations? (nationwide|worldwide)|stores? worldwide|\bin \d+ countries\b|over \d{2,} (locations|stores)", re.I)
LOCATIONS_LINK = re.compile(r"\b(find a (location|store|restaurant)|store locator|all locations|our locations|locations)\b", re.I)


def page_franchise_reason(text: str, links: list[tuple[str, str]], address: str = "") -> str:
    """Franchise signs on the restaurant's own homepage. Two or three locations of a local family business pass;
    franchise sales pages, store finders and many-location brands don't."""
    m = FRANCHISE_TEXT.search(text or "")
    if m and "not a franchise" not in (text or "").lower():
        return f"site says \"{m.group(0).strip()}\""
    loc_pages = {h.split("?")[0].rstrip("/") for h, _ in links if re.search(r"/locations?/[^/?#]+", h, re.I)}
    if len(loc_pages) >= 4:
        return f"site lists {len(loc_pages)} location pages"
    if any(re.search(r"store.?locator|store.?finder|find.?a.?(store|location)", h + " " + t, re.I) for h, t in links):
        return "site has a store finder"
    zips = set(re.findall(r"\b[A-Z]{2}\s+(\d{5})\b", text or ""))
    if len(zips) >= 5:
        return f"site lists addresses in {len(zips)} ZIP codes"
    return ""


def split_chains(rests: list[Restaurant]) -> tuple[list[Restaurant], list[tuple[Restaurant, str]]]:
    hosts = Counter()
    for r in rests:
        if r.website:
            hosts[urlparse(r.website if "//" in r.website else "//" + r.website).netloc.lower().removeprefix("www.")] += 1
    # Social/ordering hosts are shared by unrelated places; don't count them.
    for h in list(hosts):
        if any(s in h for s in SOCIAL_OR_ORDER):
            del hosts[h]
    keep, chains = [], []
    for r in rests:
        why = chain_reason(r, hosts)
        (chains if why else keep).append((r, why) if why else r)
    return keep, chains


def lead_franchise_reason(a: dict) -> str:
    """Franchise reason for a saved lead (leads.json result), using today's rules."""
    r = a.get("restaurant") or {}
    return a.get("franchise") or chain_reason(Restaurant(name=r.get("name", ""), website=r.get("website") or "",
                                                         address=r.get("address") or ""))


def drop_franchises(data: dict) -> dict:
    """Hide franchises from a scan saved before the current rules (unless the scan chose to include chains)."""
    meta = data.setdefault("meta", {})
    if meta.get("include_chains"):
        return data
    keep, extra = [], []
    for a in data.get("results", []):
        why = lead_franchise_reason(a)
        (extra if why else keep).append((a, why) if why else a)
    if extra:
        data["results"] = keep
        meta["chains_skipped"] = list(meta.get("chains_skipped") or []) + [a["restaurant"]["name"] for a, _ in extra]
        meta["chains_detail"] = list(meta.get("chains_detail") or []) + [
            {"name": a["restaurant"]["name"], "why": why} for a, why in extra]
    return data
