#!/usr/bin/env python3
"""Enrich Yad2 listings with item-page details, score them, write an Excel.

Pipeline:
  1. Grab the matching Yad2 markers (same filter as the live app).
  2. For each, open its item page and pull the rich fields the feed omits:
     entrance date, immediate-entrance flag, exact size, building height,
     elevator/AC/security, full description text (balcony/parking mentions),
     property tax, house-committee, and the create/rebounce dates (freshness).
  3. Score each 0..100 against the weighted formula below.
  4. Write ranked_apartments.xlsx (sorted best-first) + a CSV fallback.

Run:  .venv/bin/python tools/rank_report.py
"""

import json
import math
import sys
from datetime import datetime
from pathlib import Path

import yaml
from playwright.sync_api import TimeoutError as PWTimeout
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.sources import yad2  # noqa: E402
from src.sources.yad2 import UA  # noqa: E402

# ── Anchors (from OSM Nominatim) ────────────────────────────────────────────
# "closeness to הבורסה and צומת עלית" — we score by the NEAREST of the two.
ANCHORS = {
    "צומת עלית": (32.082940, 34.803209),
    "הבורסה": (32.085949, 34.802196),
}

# "now" for freshness scoring — passed in so the run is reproducible.
NOW = datetime.now()

# Neighborhood centroids (from OSM) — used to APPROXIMATE distance for Facebook
# listings, which carry no coordinates. Street-level posts would be more exact,
# but the centroid is good enough to place a post relative to the anchors.
HOOD_CENTROID = {
    "הראשונים": (32.0808251, 34.8036698),
    "חרוזים": (32.0903102, 34.8052476),
    "נחלת יצחק": (32.0750115, 34.7982415),
    "הבורסה": (32.0860277, 34.8023977),
}

# ── Scoring weights (sum = 100) ─────────────────────────────────────────────
W_DISTANCE = 30   # proximity to nearer anchor (most important)
W_PRICE = 22      # cheaper = higher
W_SIZE = 16       # bigger m² = higher
W_ROOMS = 12      # 3+ rooms
W_BALCONY = 7
W_PARKING = 7
W_FRESH = 4       # recently (re)published
W_IMMEDIATE = 2   # immediate entrance bonus

# Penalties (subtracted from the 0..100 total).
P_AGENCY = 12     # listing via a real-estate agency (תיווך) -> lower score

DIST_ZERO_AT = 1200.0   # metres: score hits 0 here
SIZE_MIN, SIZE_FULL = 50.0, 95.0   # m²: small .. full credit
FRESH_DAYS = 21.0       # older than this -> 0 freshness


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


def parse_dt(s):
    if not s:
        return None
    try:
        return datetime.fromisoformat(s.replace("Z", ""))
    except ValueError:
        return None


# ── Item-page enrichment ────────────────────────────────────────────────────

def fetch_item(page, token):
    url = f"https://www.yad2.co.il/realestate/item/{token}"
    try:
        page.goto(url, wait_until="domcontentloaded", timeout=45000)
    except PWTimeout:
        return None
    page.wait_for_timeout(2500)
    raw = page.evaluate(
        "()=>{const e=document.getElementById('__NEXT_DATA__');"
        "return e?e.textContent:null;}"
    )
    if not raw:
        return None
    try:
        qs = json.loads(raw)["props"]["pageProps"]["dehydratedState"]["queries"]
        return qs[0]["state"]["data"]
    except (KeyError, ValueError, TypeError, IndexError):
        return None


def extract_fb(listing):
    """Flatten a Facebook Listing (from fb_groups/fb_marketplace) to a record.

    FB posts have no coords; we approximate distance from the matched
    neighborhood's centroid. Size/floor/entrance aren't reliably parseable from
    free text, so they stay blank (score degrades gracefully). Balcony/parking
    come from the post body; agency from the תיווך detector.
    """
    raw = listing.raw or {}
    text = raw.get("text", "")
    hood = listing.address or ""
    centroid = HOOD_CENTROID.get(hood)
    if centroid:
        name, dist = nearest_anchor(*centroid)
    else:
        name, dist = (hood or None), None

    balcony = "מרפסת" in text or "מרפסת שמש" in text
    parking = ("חניה" in text) or ("חנייה" in text)
    # try to pull a size from the post text (e.g. 75 מ"ר)
    import re as _re
    sqm = None
    msg = _re.search(r"(\d{2,3})\s*(?:מ\"?ר|מטר|מ׳)", text)
    if msg:
        sqm = float(msg.group(1))

    return {
        "token": listing.id,
        "url": listing.url,
        "source": listing.source,
        "street": "",
        "house": "",
        "address": hood or (listing.title[:28] if listing.title else "FB"),
        "price": listing.price,
        "price_before": None,
        "rooms": listing.rooms,
        "sqm": sqm,
        "floor": None, "top_floor": None, "condition": "",
        "lat": centroid[0] if centroid else None,
        "lon": centroid[1] if centroid else None,
        "anchor": name,
        "dist_m": round(dist) if dist is not None else None,
        "dist_approx": True,   # FB distance is neighborhood-centroid, not exact
        "balcony": balcony, "parking": parking,
        "elevator": False, "ac": False, "security_room": "ממ\"ד" in text,
        "immediate": "כניסה מיידית" in text or "מיידית" in text,
        "entrance_date": "",
        "property_tax": None, "house_committee": None,
        "created": "", "rebounced": "", "fresh_days": None,
        "agency": "תיווך (FB)" if raw.get("agency") else "",
        "seen_in_groups": raw.get("seen_in_groups", 1),
        "desc": text[:500],
    }


def extract(marker, ad):
    """Merge feed marker + item-page ad into one flat record."""
    addr = marker.get("address", {}) or {}
    coords = addr.get("coords", {}) or {}
    lat = coords.get("lat")
    lon = coords.get("lon") or coords.get("lng")
    street = (addr.get("street") or {}).get("text", "")
    num = (addr.get("house") or {}).get("number", "")
    det = (ad or {}).get("additionalDetails", {}) or marker.get(
        "additionalDetails", {}) or {}
    inprop = (ad or {}).get("inProperty", {}) or {}
    dates = (ad or {}).get("dates", {}) or {}
    tags = [t.get("name", "") for t in (marker.get("tags") or [])]
    search_text = (ad or {}).get("searchText", "") or ""
    blob = search_text + " " + " ".join(tags)

    # balcony / parking: tags + description text, else assume absent
    balcony = ("מרפסת" in blob) or any("מרפס" in t for t in tags)
    parking = ("חניה" in blob) or ("חנייה" in blob) or any(
        "חני" in t for t in tags)

    name, dist = (nearest_anchor(lat, lon) if lat and lon else (None, None))

    created = parse_dt(dates.get("createdAt"))
    rebounced = parse_dt(dates.get("rebouncedAt")) or parse_dt(
        dates.get("updatedAt"))
    fresh_ref = max([d for d in [created, rebounced] if d], default=None)

    return {
        "token": marker.get("token"),
        "url": f"https://www.yad2.co.il/realestate/item/{marker.get('token')}",
        "source": "yad2",
        "dist_approx": False,
        "seen_in_groups": None,
        "street": street,
        "house": num,
        "address": " ".join(str(x) for x in [street, num] if x) or "רמת גן",
        "price": marker.get("price"),
        "price_before": marker.get("priceBeforeTag"),
        "rooms": det.get("roomsCount"),
        "sqm": det.get("squareMeter"),
        "floor": (addr.get("house") or {}).get("floor"),
        "top_floor": det.get("buildingTopFloor"),
        "condition": (det.get("propertyCondition") or {}).get("text", ""),
        "lat": lat, "lon": lon,
        "anchor": name,
        "dist_m": round(dist) if dist is not None else None,
        "balcony": balcony,
        "parking": parking,
        "elevator": bool(inprop.get("includeElevator")),
        "ac": bool(inprop.get("includeAirconditioner")),
        "security_room": bool(inprop.get("includeSecurityRoom"))
        or ("ממ\"ד" in blob),
        "immediate": bool(inprop.get("isImmediateEntrance"))
        or ("כניסה מיידית" in blob),
        "entrance_date": (det.get("entranceDate") or "")[:10],
        "property_tax": (ad or {}).get("propertyTax"),
        "house_committee": (ad or {}).get("houseCommittee"),
        "created": created.strftime("%Y-%m-%d") if created else "",
        "rebounced": rebounced.strftime("%Y-%m-%d") if rebounced else "",
        "fresh_days": (NOW - fresh_ref).days if fresh_ref else None,
        "agency": (marker.get("customer") or {}).get("agencyName", ""),
        "desc": search_text[:500],
    }


# ── Scoring ─────────────────────────────────────────────────────────────────

def clamp(x, lo=0.0, hi=1.0):
    return max(lo, min(hi, x))


def score(r, price_min, price_max):
    parts = {}

    # distance: 1.0 at the anchor, 0 at DIST_ZERO_AT (linear)
    d = r.get("dist_m")
    parts["distance"] = W_DISTANCE * (
        clamp(1 - d / DIST_ZERO_AT) if d is not None else 0.0)

    # price: cheaper better, linear across the configured window
    p = r.get("price")
    if p and price_max > price_min:
        parts["price"] = W_PRICE * clamp(
            (price_max - p) / (price_max - price_min))
    else:
        parts["price"] = 0.0

    # size: SIZE_MIN -> 0, SIZE_FULL+ -> full
    s = r.get("sqm")
    parts["size"] = W_SIZE * (
        clamp((s - SIZE_MIN) / (SIZE_FULL - SIZE_MIN)) if s else 0.0)

    # rooms: <3 ->0, 3 ->0.66, 3.5 ->0.83, 4+ ->1.0
    rooms = r.get("rooms") or 0
    rr = 0.0 if rooms < 3 else clamp((rooms - 2.0) / 2.0)
    parts["rooms"] = W_ROOMS * rr

    parts["balcony"] = W_BALCONY if r.get("balcony") else 0.0
    parts["parking"] = W_PARKING if r.get("parking") else 0.0

    fd = r.get("fresh_days")
    parts["fresh"] = W_FRESH * (
        clamp(1 - fd / FRESH_DAYS) if fd is not None else 0.0)

    parts["immediate"] = W_IMMEDIATE if r.get("immediate") else 0.0

    # penalty: agency-listed (תיווך) apartments score lower
    parts["agency_penalty"] = -P_AGENCY if r.get("agency") else 0.0

    total = round(max(0.0, sum(parts.values())), 1)
    r["score"] = total
    r["score_breakdown"] = {k: round(v, 1) for k, v in parts.items()}
    return total


# ── Main ────────────────────────────────────────────────────────────────────

def main():
    cfg = yaml.safe_load(open(ROOT / "config.yaml", encoding="utf-8"))

    cache = ROOT / "tools" / ".markers_cache.json"
    env_cache = Path("/tmp/yad2_raw.json")
    if cache.exists():
        markers = json.load(open(cache, encoding="utf-8"))
        print(f"Using cached markers ({len(markers)})", file=sys.stderr)
    elif env_cache.exists():
        markers = json.load(open(env_cache, encoding="utf-8"))
        print(f"Using /tmp cached markers ({len(markers)})", file=sys.stderr)
    else:
        print("Fetching Yad2 markers...", file=sys.stderr)
        markers = yad2._grab_markers(cfg)
    json.dump(markers, open(cache, "w"), ensure_ascii=False)

    # apply the same rooms/price/polygon filter the app uses
    from src.geo import point_in_polygon
    keep = []
    for m in markers:
        l = yad2._parse_marker(m)
        if not l:
            continue
        if l.rooms is not None and not (
                cfg["rooms_min"] <= l.rooms <= cfg["rooms_max"]):
            continue
        if l.price is not None and not (
                cfg["price_min"] <= l.price <= cfg["price_max"]):
            continue
        if l.lat and l.lng and not point_in_polygon(
                l.lat, l.lng, cfg["polygon"]):
            continue
        keep.append(m)
    print(f"{len(keep)} listings match filter; enriching...", file=sys.stderr)

    records = []
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        ctx = browser.new_context(locale="he-IL", user_agent=UA)
        page = ctx.new_page()
        for i, m in enumerate(keep, 1):
            token = m.get("token")
            ad = fetch_item(page, token)
            rec = extract(m, ad)
            records.append(rec)
            print(f"  [{i}/{len(keep)}] {token} {rec['address']} "
                  f"enriched={'Y' if ad else 'n'}", file=sys.stderr)
            page.wait_for_timeout(600)
        browser.close()

    # ── Facebook sources (optional; only if a session exists) ──
    from src.sources import fb_common, fb_groups, fb_marketplace
    if cfg.get("sources", {}).get("facebook_groups") or cfg.get(
            "sources", {}).get("facebook_marketplace"):
        if fb_common.has_session():
            for name, fn, flag in [
                ("fb_marketplace", fb_marketplace.fetch,
                 "facebook_marketplace"),
                ("fb_groups", fb_groups.fetch, "facebook_groups"),
            ]:
                if not cfg["sources"].get(flag):
                    continue
                try:
                    items = fn(cfg)
                    print(f"[{name}] {len(items)} listings", file=sys.stderr)
                    for l in items:
                        records.append(extract_fb(l))
                except Exception as e:  # noqa: BLE001
                    print(f"[{name}] ERROR: {e}", file=sys.stderr)
        else:
            print("[facebook] no session — skipping (run fb_login)",
                  file=sys.stderr)

    # Cross-source content dedupe (a FB offer reposted; or FB vs FB)
    seen_ck, uniq = set(), []
    for r in records:
        ck = None
        d = r.get("desc")
        if r.get("source", "yad2") != "yad2" and d:
            from src.sources.fb_common import content_key
            ck = content_key(d)
        if ck and ck in seen_ck:
            continue
        if ck:
            seen_ck.add(ck)
        uniq.append(r)
    records = uniq

    for r in records:
        score(r, cfg["price_min"], cfg["price_max"])
    records.sort(key=lambda x: x["score"], reverse=True)

    json.dump(records, open(ROOT / "ranked_apartments.json", "w"),
              ensure_ascii=False, indent=1)
    write_excel(records, ROOT / "ranked_apartments.xlsx")
    print(f"\nWrote {len(records)} ranked listings -> ranked_apartments.xlsx")
    print("Top 5:")
    for r in records[:5]:
        print(f"  {r['score']:5}  {r['address']:28} ₪{r['price']}  "
              f"{r['sqm']}m²  {r['dist_m']}m→{r['anchor']}")
    return 0


def write_excel(records, path):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    cols = [
        ("ציון", "score"), ("מקור", "source"), ("כתובת", "address"),
        ("מחיר", "price"),
        ("מחיר לפני", "price_before"), ("חדרים", "rooms"), ('מ"ר', "sqm"),
        ("קומה", "floor"), ("מתוך", "top_floor"), ("מרחק (מ')", "dist_m"),
        ("מרחק משוער", "dist_approx"),
        ("עוגן קרוב", "anchor"), ("מרפסת", "balcony"), ("חניה", "parking"),
        ("מעלית", "elevator"), ('ממ"ד', "security_room"),
        ("מיידי", "immediate"), ("תאריך כניסה", "entrance_date"),
        ("פורסם", "created"), ("עודכן", "rebounced"), ("גיל (ימים)",
                                                       "fresh_days"),
        ("מצב", "condition"), ("ארנונה", "property_tax"),
        ("ועד בית", "house_committee"), ("תיווך", "agency"),
        ("בכמה קבוצות", "seen_in_groups"),
        ("קישור", "url"),
    ]
    wb = Workbook()
    ws = wb.active
    ws.title = "דירות מדורגות"
    ws.sheet_view.rightToLeft = True

    head_fill = PatternFill("solid", fgColor="2C368C")
    head_font = Font(bold=True, color="FFFFFF")
    for c, (title, _) in enumerate(cols, 1):
        cell = ws.cell(1, c, title)
        cell.fill = head_fill
        cell.font = head_font
        cell.alignment = Alignment(horizontal="center", vertical="center")

    def band(score):
        if score >= 70:
            return "C6EFCE"
        if score >= 55:
            return "FFEB9C"
        return "FFFFFF"

    src_label = {"yad2": "יד2", "fb_groups": "פייסבוק",
                 "fb_marketplace": "מרקטפלייס"}
    for row, r in enumerate(records, 2):
        fill = PatternFill("solid", fgColor=band(r["score"]))
        for c, (_, key) in enumerate(cols, 1):
            v = r.get(key)
            if key == "source":
                v = src_label.get(v, v)
            elif key == "seen_in_groups":
                v = v if (v and v > 1) else ""
            elif isinstance(v, bool):
                v = "✓" if v else ""
            cell = ws.cell(row, c, v)
            cell.alignment = Alignment(horizontal="center")
            if key == "score":
                cell.font = Font(bold=True)
            cell.fill = fill

    widths = {"address": 26, "url": 42, "agency": 18, "condition": 12,
              "entrance_date": 13, "created": 11, "rebounced": 11,
              "anchor": 11}
    for c, (_, key) in enumerate(cols, 1):
        ws.column_dimensions[get_column_letter(c)].width = widths.get(key, 9)
    ws.freeze_panes = "A2"
    wb.save(path)


if __name__ == "__main__":
    raise SystemExit(main())
