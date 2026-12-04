"""Find restaurants inside a radius.

Sources, merged and de-duplicated:
  * Google Places API (New)  - needs GOOGLE_PLACES_API_KEY. Best data: website, hours, rating.
  * Yelp Fusion API          - needs YELP_API_KEY. Rating, review count, claimed status.
  * OpenStreetMap (Overpass) - free, no key. Used as a fallback or extra coverage.
"""
from __future__ import annotations

import difflib
import math
import os
import re
import sys
import time

import requests

from .models import Restaurant

UA = "RestaurantSiteAudit/1.0 (local restaurant website audit tool)"
GOOGLE_FIELDS = ",".join(
    "places." + f for f in [
        "id", "displayName", "formattedAddress", "location", "websiteUri",
        "nationalPhoneNumber", "internationalPhoneNumber", "rating", "userRatingCount",
        "regularOpeningHours", "businessStatus", "googleMapsUri", "photos",
        "primaryTypeDisplayName", "priceLevel",
    ]
)
GOOGLE_TYPES = ["restaurant", "cafe", "bakery", "meal_takeaway", "bar"]


LOG_HOOK = None  # the app sets this to show progress in its window


def log(msg: str) -> None:
    if LOG_HOOK:
        LOG_HOOK(msg.strip())
    else:
        print(msg, file=sys.stderr, flush=True)


# ---------------------------------------------------------------- geometry
def haversine_m(lat1, lng1, lat2, lng2) -> float:
    r = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def offset(lat, lng, dx_m, dy_m):
    """Move a point dx metres east and dy metres north."""
    return (lat + dy_m / 111320.0,
            lng + dx_m / (111320.0 * math.cos(math.radians(lat))))


def geocode(query: str) -> tuple[float, float]:
    m = re.match(r"^\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*$", query)
    if m:
        return float(m.group(1)), float(m.group(2))
    key = os.environ.get("GOOGLE_PLACES_API_KEY")
    if key:
        # Places Text Search resolves "Arcadia, CA" with the same API the scan uses,
        # so no separate Geocoding API needs enabling.
        r = requests.post("https://places.googleapis.com/v1/places:searchText",
                          json={"textQuery": query, "pageSize": 1},
                          headers={"X-Goog-Api-Key": key, "X-Goog-FieldMask": "places.location"}, timeout=20)
        loc = (r.json().get("places") or [{}])[0].get("location") if r.status_code == 200 else None
        if loc:
            return loc["latitude"], loc["longitude"]
        log(f"  Google couldn't place {query!r} (HTTP {r.status_code}); trying OpenStreetMap")
    r = requests.get("https://nominatim.openstreetmap.org/search",
                     params={"q": query, "format": "json", "limit": 1},
                     headers={"User-Agent": UA}, timeout=20)
    r.raise_for_status()
    res = r.json()
    if not res:
        raise SystemExit(f"Could not find a location for {query!r}")
    return float(res[0]["lat"]), float(res[0]["lon"])


# ---------------------------------------------------------------- Google
def _google_nearby(key, lat, lng, radius):
    body = {
        "includedTypes": GOOGLE_TYPES,
        "maxResultCount": 20,
        "rankPreference": "DISTANCE",
        "locationRestriction": {"circle": {"center": {"latitude": lat, "longitude": lng},
                                           "radius": float(min(radius, 50000))}},
    }
    r = requests.post("https://places.googleapis.com/v1/places:searchNearby", json=body,
                      headers={"X-Goog-Api-Key": key, "X-Goog-FieldMask": GOOGLE_FIELDS},
                      timeout=30)
    if r.status_code != 200:
        raise RuntimeError(f"Google Places error {r.status_code}: {r.text[:300]}")
    return r.json().get("places", [])


def google_places(lat, lng, radius_m, max_calls=40) -> list[Restaurant]:
    """Nearby Search returns at most 20 places per call, so the area is split into
    smaller squares wherever a call comes back full (a simple quadtree)."""
    key = os.environ.get("GOOGLE_PLACES_API_KEY")
    if not key:
        return []
    seen: dict[str, dict] = {}
    queue = [(lat, lng, 2 * radius_m)]  # (centre, square side)
    calls = 0
    while queue and calls < max_calls:
        clat, clng, side = queue.pop(0)
        # Skip squares that lie fully outside the search circle.
        if haversine_m(lat, lng, clat, clng) - side / math.sqrt(2) > radius_m:
            continue
        places = _google_nearby(key, clat, clng, side / math.sqrt(2))
        calls += 1
        for p in places:
            seen[p["id"]] = p
        if len(places) >= 20 and side > 300:
            q = side / 4
            for dx, dy in [(-q, -q), (q, -q), (-q, q), (q, q)]:
                queue.append((*offset(clat, clng, dx, dy), side / 2))
    if queue:
        log(f"  Google: stopped after {calls} calls (raise --max-google-calls for full coverage)")
    log(f"  Google: {len(seen)} places from {calls} calls")

    out = []
    for p in seen.values():
        loc = p.get("location", {})
        hours = (p.get("regularOpeningHours") or {}).get("weekdayDescriptions", [])
        out.append(Restaurant(
            name=(p.get("displayName") or {}).get("text", "?"),
            lat=loc.get("latitude"), lng=loc.get("longitude"),
            address=p.get("formattedAddress", ""),
            phone=p.get("nationalPhoneNumber", ""),
            website=p.get("websiteUri", ""),
            cuisine=(p.get("primaryTypeDisplayName") or {}).get("text", ""),
            sources=["google"],
            google={
                "place_id": p["id"],
                "rating": p.get("rating"),
                "reviews": p.get("userRatingCount", 0),
                "hours": hours,
                "business_status": p.get("businessStatus", ""),
                "maps_url": p.get("googleMapsUri", ""),
                "photo_count": len(p.get("photos", []) or []),
                "website": p.get("websiteUri", ""),
                "phone": p.get("nationalPhoneNumber", ""),
                "price_level": p.get("priceLevel", ""),
            },
        ))
    return out


# ---------------------------------------------------------------- Yelp
def yelp_businesses(lat, lng, radius_m, details=True) -> list[Restaurant]:
    key = os.environ.get("YELP_API_KEY")
    if not key:
        return []
    h = {"Authorization": f"Bearer {key}"}
    out, offset_n = [], 0
    while offset_n < 240:  # Yelp caps limit + offset at 240
        r = requests.get("https://api.yelp.com/v3/businesses/search", headers=h, timeout=30, params={
            "latitude": lat, "longitude": lng, "radius": int(min(radius_m, 40000)),
            "categories": "restaurants,food", "limit": 50, "offset": offset_n, "sort_by": "distance"})
        if r.status_code != 200:
            log(f"  Yelp error {r.status_code}: {r.text[:200]}")
            break
        biz = r.json().get("businesses", [])
        for b in biz:
            loc, co = b.get("location", {}), b.get("coordinates", {})
            out.append(Restaurant(
                name=b.get("name", "?"), lat=co.get("latitude"), lng=co.get("longitude"),
                address=", ".join(loc.get("display_address", [])),
                phone=b.get("display_phone", ""),
                cuisine=", ".join(c["title"] for c in b.get("categories", [])),
                sources=["yelp"],
                yelp={"id": b["id"], "rating": b.get("rating"), "reviews": b.get("review_count", 0),
                      "url": (b.get("url") or "").split("?")[0], "is_closed": b.get("is_closed"),
                      "price": b.get("price", ""), "phone": b.get("display_phone", "")},
            ))
        if len(biz) < 50:
            break
        offset_n += 50
    if details:
        for rest in out:
            try:
                d = requests.get(f"https://api.yelp.com/v3/businesses/{rest.yelp['id']}",
                                 headers=h, timeout=20)
                if d.status_code == 200:
                    j = d.json()
                    rest.yelp["is_claimed"] = j.get("is_claimed")
                    rest.yelp["has_hours"] = bool(j.get("hours"))
                    rest.yelp["photo_count"] = len(j.get("photos", []))
                time.sleep(0.1)
            except requests.RequestException:
                pass
    log(f"  Yelp: {len(out)} businesses")
    return out


# ---------------------------------------------------------------- OpenStreetMap
def osm_restaurants(lat, lng, radius_m) -> list[Restaurant]:
    q = f"""[out:json][timeout:90];
    nwr["amenity"~"^(restaurant|fast_food|cafe|food_court|ice_cream|bar|pub)$"]["name"]
       (around:{int(radius_m)},{lat},{lng});
    out center tags;"""
    try:
        r = requests.post("https://overpass-api.de/api/interpreter", data={"data": q},
                          headers={"User-Agent": UA}, timeout=120)
        r.raise_for_status()
    except requests.RequestException as e:
        log(f"  OpenStreetMap lookup failed: {e}")
        return []
    out = []
    for el in r.json().get("elements", []):
        t = el.get("tags", {})
        la = el.get("lat") or el.get("center", {}).get("lat")
        lo = el.get("lon") or el.get("center", {}).get("lon")
        addr = " ".join(x for x in [t.get("addr:housenumber"), t.get("addr:street")] if x)
        city = ", ".join(x for x in [t.get("addr:city"), t.get("addr:state"), t.get("addr:postcode")] if x)
        out.append(Restaurant(
            name=t.get("name", "?"), lat=la, lng=lo,
            address=", ".join(x for x in [addr, city] if x),
            phone=t.get("phone") or t.get("contact:phone", ""),
            website=t.get("website") or t.get("contact:website") or t.get("url", ""),
            cuisine=t.get("cuisine", "").replace(";", ", ").replace("_", " "),
            sources=["osm"],
            osm={"id": f"{el['type']}/{el['id']}", "opening_hours": t.get("opening_hours", ""),
                 "email": t.get("email") or t.get("contact:email", ""),
                 "instagram": t.get("contact:instagram", ""), "facebook": t.get("contact:facebook", "")},
        ))
    log(f"  OpenStreetMap: {len(out)} places")
    return out


# ---------------------------------------------------------------- merge
def digits(phone: str) -> str:
    d = re.sub(r"\D", "", phone or "")
    return d[-10:] if len(d) >= 10 else ""


def _norm(name: str) -> str:
    name = name.lower().replace("&", "and")
    name = re.sub(r"[^a-z0-9 ]", "", name)
    return re.sub(r"\b(the|restaurant|cafe|kitchen|grill|bar)\b", "", name).strip()


def _same(a: Restaurant, b: Restaurant) -> bool:
    if digits(a.phone) and digits(a.phone) == digits(b.phone):
        return True
    if None in (a.lat, a.lng, b.lat, b.lng):
        return False
    close = haversine_m(a.lat, a.lng, b.lat, b.lng) < 150
    sim = difflib.SequenceMatcher(None, _norm(a.name), _norm(b.name)).ratio()
    return close and sim > 0.72


def merge(groups: list[list[Restaurant]]) -> list[Restaurant]:
    merged: list[Restaurant] = []
    for group in groups:
        for r in group:
            match = next((m for m in merged if _same(m, r)), None)
            if not match:
                merged.append(r)
                continue
            for src in r.sources:
                if src not in match.sources:
                    match.sources.append(src)
            match.google = match.google or r.google
            match.yelp = match.yelp or r.yelp
            match.osm = match.osm or r.osm
            for f in ("address", "phone", "website", "cuisine"):
                if not getattr(match, f) and getattr(r, f):
                    setattr(match, f, getattr(r, f))
    return merged


def discover(lat, lng, radius_m, use_osm="auto", max_google_calls=40, yelp_details=True):
    groups = []
    g = google_places(lat, lng, radius_m, max_google_calls)
    groups.append(g)
    y = yelp_businesses(lat, lng, radius_m, yelp_details)
    groups.append(y)
    if use_osm == "always" or (use_osm == "auto" and not g):
        groups.append(osm_restaurants(lat, lng, radius_m))
    rests = merge(groups)
    for r in rests:
        if r.lat is not None:
            r.distance_m = round(haversine_m(lat, lng, r.lat, r.lng))
    rests = [r for r in rests if r.distance_m is None or r.distance_m <= radius_m * 1.05]
    rests = [r for r in rests if r.google.get("business_status", "OPERATIONAL") == "OPERATIONAL"
             and not r.yelp.get("is_closed")]
    rests.sort(key=lambda r: r.distance_m or 0)
    return rests
