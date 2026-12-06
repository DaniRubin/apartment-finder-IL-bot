"""Score a Listing 0..100 for desirability, source-agnostic.

This is the LIVE scorer used by the email pipeline. It works off the normalized
Listing plus whatever each source stashed in `raw`, reading the listing's own
data/text for every signal it can.

MISSING-DATA POLICY (per user): when a signal is genuinely UNKNOWN for a
listing, it earns HALF credit for that component — never zero. We only award
zero when we positively know the feature is absent, and we only subtract the
agency penalty when we positively detect an agency. This keeps a data-poor
source (Facebook posts, Madlan's amenity-less API) from being unfairly sunk
below a data-rich one just for lacking fields.

Where each signal comes from:
  * Yad2   — feed marker: additionalDetails.squareMeter (size), tags[] (balcony
             = "מרפסת", parking = "חניה"). No extra page load.
  * Madlan — searchPoi: area (size). Amenities aren't in the API and item pages
             are bot-walled, so balcony/parking are UNKNOWN -> half credit.
  * FB     — the post body text (raw.text): size/balcony/parking/agency parsed
             from free text.

`tools/rank_report.py` does a richer, slower pass (opens each Yad2 item page)
but shares these weights so the two rankings stay comparable.
"""

import math
import re

# ── Anchors: "closeness to הבורסה and צומת עלית" — score by the NEARER one ────
ANCHORS = {
    "צומת עלית": (32.082940, 34.803209),
    "הבורסה": (32.085949, 34.802196),
}

# Neighborhood centroids — used to APPROXIMATE distance for Facebook listings,
# which carry no coordinates (we place them at their matched hood's centroid).
HOOD_CENTROID = {
    "הראשונים": (32.0808251, 34.8036698),
    "חרוזים": (32.0903102, 34.8052476),
    "נחלת יצחק": (32.0750115, 34.7982415),
    "הבורסה": (32.0860277, 34.8023977),
}

# ── Weights (sum = 100) + penalties ──────────────────────────────────────────
W_DISTANCE = 30
W_PRICE = 22
W_SIZE = 16
W_ROOMS = 12
W_BALCONY = 7
W_PARKING = 7
W_IMMEDIATE = 2
W_FRESH = 4
P_AGENCY = 12

DIST_ZERO_AT = 1200.0           # metres: distance score hits 0 here
SIZE_MIN, SIZE_FULL = 50.0, 95.0  # m²: small .. full credit

HALF = 0.5  # credit fraction awarded when a signal is UNKNOWN


def clamp(x, lo=0.0, hi=1.0):
    return max(lo, min(hi, x))


def haversine(a, b):
    """Metres between (lat,lon) a and b."""
    R = 6371000.0
    la1, lo1, la2, lo2 = map(math.radians, [a[0], a[1], b[0], b[1]])
    h = (math.sin((la2 - la1) / 2) ** 2
         + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2)
    return 2 * R * math.asin(math.sqrt(h))


def nearest_anchor(lat, lon):
    best_name, best_d = None, 1e9
    for name, pt in ANCHORS.items():
        d = haversine((lat, lon), pt)
        if d < best_d:
            best_name, best_d = name, d
    return best_name, best_d


# ── Signal extraction (returns value or None=unknown) ────────────────────────

def _distance_m(l):
    """Metres to the nearer anchor: exact for real coords, hood-centroid approx
    for FB, None if we can't place it at all."""
    if l.lat is not None and l.lng is not None:
        return nearest_anchor(l.lat, l.lng)[1]
    centroid = HOOD_CENTROID.get((l.address or "").strip())
    if centroid:
        return nearest_anchor(*centroid)[1]
    return None


def _yad2_tags_text(raw):
    """Join Yad2 feed tag names (e.g. 'חניה', '2 מרפסות') into one blob."""
    tags = raw.get("tags") or []
    return " ".join(t.get("name", "") for t in tags if isinstance(t, dict))


def _text_blob(l):
    """All free text we have for this listing: FB body, Yad2 tags/searchText."""
    raw = l.raw or {}
    parts = [raw.get("text", ""), raw.get("searchText", ""), _yad2_tags_text(raw)]
    return " ".join(str(p) for p in parts if p)


def _size_sqm(l):
    """Square metres from source fields, else parsed from text; None if unknown."""
    raw = l.raw or {}
    for key in ("squareMeter", "area"):          # Yad2 top-level / Madlan poi
        v = raw.get(key)
        if isinstance(v, (int, float)) and v > 0:
            return float(v)
    det = raw.get("additionalDetails") or {}      # Yad2 nested
    v = det.get("squareMeter")
    if isinstance(v, (int, float)) and v > 0:
        return float(v)
    m = re.search(r"(\d{2,3})\s*(?:מ\"?ר|מטר|מ׳)", _text_blob(l))  # FB text
    return float(m.group(1)) if m else None


def _has(blob, pattern):
    """True if pattern is found in blob, else None (UNKNOWN, not False).

    We never assert a feature is *absent*: Yad2 tags and FB posts aren't
    exhaustive, so 'no mention' means we don't know, which the scorer treats as
    half credit rather than zero.
    """
    return True if re.search(pattern, blob) else None


# ── Scoring ──────────────────────────────────────────────────────────────────

def _graded(value, ramp_fn, weight):
    """weight*ramp(value) if known; half the weight if value is None (unknown)."""
    if value is None:
        return weight * HALF
    return weight * clamp(ramp_fn(value))


def _boolean(flag, weight):
    """Full weight if known-true, half if unknown (None), zero if known-false."""
    if flag is None:
        return weight * HALF
    return weight if flag else 0.0


def score(l, price_min, price_max):
    """Compute and attach a 0..100 score (+ breakdown) to Listing l; return it."""
    blob = _text_blob(l)
    parts = {}

    parts["distance"] = _graded(
        _distance_m(l), lambda d: 1 - d / DIST_ZERO_AT, W_DISTANCE)

    price = l.price if (l.price and price_max > price_min) else None
    parts["price"] = _graded(
        price, lambda p: (price_max - p) / (price_max - price_min), W_PRICE)

    parts["size"] = _graded(
        _size_sqm(l), lambda s: (s - SIZE_MIN) / (SIZE_FULL - SIZE_MIN), W_SIZE)

    parts["rooms"] = _graded(
        l.rooms or None,
        lambda r: 0.0 if r < 3 else (r - 2.0) / 2.0, W_ROOMS)

    parts["balcony"] = _boolean(_has(blob, r"מרפס"), W_BALCONY)
    parts["parking"] = _boolean(_has(blob, r"חני[יה]"), W_PARKING)
    parts["immediate"] = _boolean(_has(blob, r"מיידי"), W_IMMEDIATE)

    # Freshness: only rank_report (item-page) knows this; live path -> unknown.
    parts["fresh"] = W_FRESH * HALF

    # Penalty only when we POSITIVELY detect an agency (unknown != penalty).
    agency = bool((l.raw or {}).get("agency")) or bool(re.search(r"תיווך", blob))
    parts["agency_penalty"] = -P_AGENCY if agency else 0.0

    total = round(clamp(sum(parts.values()), 0.0, 100.0), 1)
    l.score = total
    l.score_breakdown = {k: round(v, 1) for k, v in parts.items()}
    return total
