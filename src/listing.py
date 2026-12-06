"""Normalized listing used across all sources."""

from dataclasses import dataclass, field


@dataclass
class Listing:
    source: str                 # "yad2" | "fb_marketplace" | "fb_groups"
    id: str                     # stable per-source id, used for dedupe
    url: str
    title: str = ""
    price: float | None = None  # ILS / month
    rooms: float | None = None
    lat: float | None = None
    lng: float | None = None
    address: str = ""
    image: str = ""
    score: float | None = None       # 0..100 desirability, filled by scoring
    score_breakdown: dict = field(default_factory=dict)
    raw: dict = field(default_factory=dict)

    @property
    def dedupe_key(self):
        return f"{self.source}:{self.id}"
