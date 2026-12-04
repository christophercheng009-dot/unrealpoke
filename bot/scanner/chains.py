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
din tai fung|california pizza kitchen|haidilao|cpk|potato corner|kee wah|marugame|85°c|85c bakery|paris baguette|tous les jours|boiling point|kura sushi|sushiro|
wingstop|krispy kreme|cinnabon|auntie anne's|wetzel's|hot dog on a stick|philz|peet's|coffee bean|dutch bros|
the coffee bean|nothing bundt|crumbl|insomnia cookies|smoothie king|tropical smoothie|7-eleven|costco|target|
ralphs|vons|albertsons|whole foods|trader joe|sprouts|99 ranch|h mart|hmart|mitsuwa|jinya|ippudo|ichiran|
kbbq|gen korean|cava|halal guys|nando's|portillo's|wienerschnitzel|church's|el super|super a|stater bros"""
# Anchored to the start of the name so "Matt Denny's" isn't mistaken for "Denny's".
KNOWN_RX = re.compile(r"^(the\s+)?(" + "|".join(x.strip() for x in KNOWN.replace("\n", "").split("|") if x.strip()) + r")\b", re.I)
# Store-locator style URLs: brand.com/locations/arcadia, /store/1234, /restaurants/ca/...
LOCATOR_RX = re.compile(r"/(locations?|stores?|store-locator|restaurants?|find-us|ca|us)/[^/]+", re.I)


def chain_reason(r: Restaurant, domain_counts: Counter) -> str:
    if KNOWN_RX.search(r.name):
        return "known chain"
    if r.website:
        u = urlparse(r.website if "//" in r.website else "//" + r.website)
        host = u.netloc.lower().removeprefix("www.")
        if domain_counts.get(host, 0) >= 2:
            return f"shares website {host} with other locations"
        if LOCATOR_RX.search(u.path or ""):
            return "website is a store-locator page"
    return ""


def split_chains(rests: list[Restaurant]) -> tuple[list[Restaurant], list[tuple[Restaurant, str]]]:
    hosts = Counter()
    for r in rests:
        if r.website:
            hosts[urlparse(r.website if "//" in r.website else "//" + r.website).netloc.lower().removeprefix("www.")] += 1
    # Social/ordering hosts are shared by unrelated places; don't count them.
    for h in list(hosts):
        if any(s in h for s in ("facebook", "instagram", "doordash", "toasttab", "square", "yelp", "linktr", "google")):
            del hosts[h]
    keep, chains = [], []
    for r in rests:
        why = chain_reason(r, hosts)
        (chains if why else keep).append((r, why) if why else r)
    return keep, chains
