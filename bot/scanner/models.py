"""Data shapes shared by discovery, auditing and reporting."""
from __future__ import annotations

from dataclasses import dataclass, field, asdict
from typing import Any

PASS, WARN, FAIL, MANUAL = "pass", "warn", "fail", "manual"


@dataclass
class Restaurant:
    name: str
    lat: float | None = None
    lng: float | None = None
    address: str = ""
    phone: str = ""
    website: str = ""
    distance_m: float | None = None
    cuisine: str = ""
    sources: list[str] = field(default_factory=list)
    # Listing data, filled in when the API keys are available.
    google: dict[str, Any] = field(default_factory=dict)
    yelp: dict[str, Any] = field(default_factory=dict)
    osm: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class CheckResult:
    num: int            # checklist number (1-23); listing checks use 100+
    title: str
    group: str
    status: str         # pass / warn / fail / manual
    detail: str         # what the bot actually saw
    missing: str = ""   # plain-English "what the site doesn't have", for the pitch
    weight: float = 1.0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Audit:
    restaurant: Restaurant
    site_url: str = ""
    final_url: str = ""
    reachable: bool = False
    platform: str = ""
    error: str = ""
    # has_site | no_site | social_only | ordering_only | directory_site | down | parked | blocked
    site_status: str = "has_site"
    no_site_confidence: str = ""   # high = Google itself has no website on file
    pitch: list[str] = field(default_factory=list)  # tailored talking points for no-site leads
    checks: list[CheckResult] = field(default_factory=list)
    listing_checks: list[CheckResult] = field(default_factory=list)
    site_score: int = 0
    opportunity: int = 0
    screenshots: dict[str, str] = field(default_factory=dict)
    rendered: bool = False
    own_site_search: dict[str, Any] = field(default_factory=dict)  # see scanner/findsite.py
    pitch_notes: list[str] = field(default_factory=list)          # extra talking points
    franchise: str = ""   # why it looks like a chain/franchise, found on its own site ('' = independent)

    @property
    def has_site(self) -> bool:
        return self.site_status == "has_site"

    @property
    def no_site(self) -> bool:
        """A lead with no working website of its own (not: a site we just couldn't check)."""
        return self.site_status in ("no_site", "social_only", "ordering_only", "directory_site", "down", "parked")

    @property
    def missing(self) -> list[str]:
        if self.pitch and self.site_status == "directory_site":   # graded too: list what the page misses
            return self.pitch_notes + self.pitch + [c.missing for c in self.checks + self.listing_checks
                                                    if c.status in (FAIL, WARN) and c.missing]
        if self.pitch:
            return self.pitch_notes + self.pitch + [c.missing for c in self.listing_checks if c.status in (FAIL, WARN) and c.missing]
        out = self.pitch_notes + [c.missing for c in self.checks + self.listing_checks
               if c.status in (FAIL, WARN) and c.missing]
        return out

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["missing"] = self.missing
        return d
