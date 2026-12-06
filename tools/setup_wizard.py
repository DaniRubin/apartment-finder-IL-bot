#!/usr/bin/env python3
"""Interactive first-run setup — makes apartment-finder personal to each user.

Asks the person, in plain language, for:
  1. The Gmail that will SEND the alert emails + its App Password  -> .env
  2. Who should RECEIVE the alerts (one or more addresses)         -> email_to
  3. Rooms & price range                                          -> config.yaml
  4. Which AREAS they want apartments in (by name)                -> resolved via
     OpenStreetMap into a real map polygon (used by Yad2 + Madlan) AND a
     street/neighborhood catalog (used to geo-match Facebook posts, which carry
     no coordinates).

It then writes `.env` and `config.yaml` for THAT person and returns. Re-running
it reconfigures from scratch (after confirming).

Run:  .venv/bin/python -m tools.setup_wizard
(usually you don't run this directly — `src.main` launches it on first use.)

Notes
-----
* Area resolution needs network access to OpenStreetMap (Nominatim + Overpass).
  If the person is offline or an area can't be resolved, we fall back to asking
  them to accept the shipped Ramat-Gan default polygon so setup still completes.
* We never print the App Password back to the screen.
"""

import json
import re
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
ENV_PATH = ROOT / ".env"
CONFIG_PATH = ROOT / "config.yaml"

NOMINATIM = "https://nominatim.openstreetmap.org/search"
OVERPASS = [
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
]
UA = "apartment-finder-il-bot/1.0 (personal setup; OSM area lookup)"
HW_SKIP = {"motorway", "trunk", "motorway_link", "trunk_link"}

# City -> (Yad2 numeric city id, Madlan rentals URL). Used to scope the two
# coordinate-based sources to the right city; the polygon still does the precise
# filtering. Unknown cities fall back to Ramat Gan with a warning.
CITY_TABLE = {
    "רמת גן": (8600, "https://www.madlan.co.il/for-rent/%D7%A8%D7%9E%D7%AA-%D7%92%D7%9F-%D7%99%D7%A9%D7%A8%D7%90%D7%9C"),
    "תל אביב": (5000, "https://www.madlan.co.il/for-rent/%D7%AA%D7%9C-%D7%90%D7%91%D7%99%D7%91-%D7%99%D7%A4%D7%95-%D7%99%D7%A9%D7%A8%D7%90%D7%9C"),
    "תל אביב יפו": (5000, "https://www.madlan.co.il/for-rent/%D7%AA%D7%9C-%D7%90%D7%91%D7%99%D7%91-%D7%99%D7%A4%D7%95-%D7%99%D7%A9%D7%A8%D7%90%D7%9C"),
    "גבעתיים": (6300, "https://www.madlan.co.il/for-rent/%D7%92%D7%91%D7%A2%D7%AA%D7%99%D7%99%D7%9D-%D7%99%D7%A9%D7%A8%D7%90%D7%9C"),
    "ירושלים": (3000, "https://www.madlan.co.il/for-rent/%D7%99%D7%A8%D7%95%D7%A9%D7%9C%D7%99%D7%9D-%D7%99%D7%A9%D7%A8%D7%90%D7%9C"),
    "חיפה": (4000, "https://www.madlan.co.il/for-rent/%D7%97%D7%99%D7%A4%D7%94-%D7%99%D7%A9%D7%A8%D7%90%D7%9C"),
    "הרצליה": (6400, "https://www.madlan.co.il/for-rent/%D7%94%D7%A8%D7%A6%D7%9C%D7%99%D7%94-%D7%99%D7%A9%D7%A8%D7%90%D7%9C"),
    "פתח תקווה": (7900, "https://www.madlan.co.il/for-rent/%D7%A4%D7%AA%D7%97-%D7%AA%D7%A7%D7%95%D7%95%D7%94-%D7%99%D7%A9%D7%A8%D7%90%D7%9C"),
    "ראשון לציון": (8300, "https://www.madlan.co.il/for-rent/%D7%A8%D7%90%D7%A9%D7%95%D7%9F-%D7%9C%D7%A6%D7%99%D7%95%D7%9F-%D7%99%D7%A9%D7%A8%D7%90%D7%9C"),
    "בת ים": (6200, "https://www.madlan.co.il/for-rent/%D7%91%D7%AA-%D7%99%D7%9D-%D7%99%D7%A9%D7%A8%D7%90%D7%9C"),
    "חולון": (6600, "https://www.madlan.co.il/for-rent/%D7%97%D7%95%D7%9C%D7%95%D7%9F-%D7%99%D7%A9%D7%A8%D7%90%D7%9C"),
}
DEFAULT_CITY = "רמת גן"

# Shipped fallback polygon (four Ramat Gan / Givatayim / TA neighborhoods) used
# if OSM resolution fails so setup can still finish.
FALLBACK_POLYGON = [
    [32.069935, 34.802175], [32.072382, 34.794718], [32.072633, 34.794009],
    [32.073560, 34.793914], [32.073918, 34.793895], [32.075041, 34.793888],
    [32.075624, 34.794110], [32.093159, 34.801880], [32.093629, 34.802270],
    [32.093662, 34.802347], [32.091046, 34.809427], [32.089823, 34.809857],
    [32.082282, 34.808417], [32.081470, 34.808254], [32.079951, 34.807893],
    [32.070429, 34.802595],
]


# ── tiny input helpers ───────────────────────────────────────────────────────
def ask(prompt, default=None, required=True):
    suffix = f" [{default}]" if default is not None else ""
    while True:
        val = input(f"{prompt}{suffix}: ").strip()
        if not val and default is not None:
            return default
        if val or not required:
            return val
        print("  (required — please enter a value)")


def ask_float(prompt, default):
    while True:
        raw = ask(prompt, default=str(default))
        try:
            return float(raw)
        except ValueError:
            print("  (please enter a number, e.g. 3 or 3.5)")


def ask_yes(prompt, default=True):
    d = "Y/n" if default else "y/N"
    raw = input(f"{prompt} [{d}]: ").strip().lower()
    if not raw:
        return default
    return raw in ("y", "yes", "כן")


EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def ask_email(prompt, default=None):
    while True:
        val = ask(prompt, default=default)
        if EMAIL_RE.match(val):
            return val
        print("  (that doesn't look like an email — e.g. you@gmail.com)")


def ask_emails(prompt):
    """One or more recipient addresses, comma/space separated."""
    while True:
        raw = ask(prompt)
        parts = [p.strip() for p in re.split(r"[,\s]+", raw) if p.strip()]
        bad = [p for p in parts if not EMAIL_RE.match(p)]
        if parts and not bad:
            # de-dupe, keep order
            seen, out = set(), []
            for p in parts:
                if p.lower() not in seen:
                    seen.add(p.lower())
                    out.append(p)
            return out
        print(f"  (invalid: {', '.join(bad) or 'none entered'} — try again)")


# ── OpenStreetMap area resolution ────────────────────────────────────────────
def _get(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read())


def _overpass(query, tries=6):
    data = urllib.parse.urlencode({"data": query}).encode()
    last = None
    for attempt in range(tries):
        ep = OVERPASS[attempt % len(OVERPASS)]
        req = urllib.request.Request(ep, data=data, headers={"User-Agent": UA})
        try:
            with urllib.request.urlopen(req, timeout=50) as r:
                body = r.read()
            if body[:1] in (b"{", b"["):
                return json.loads(body)
            last = body[:160]
        except Exception as e:  # noqa: BLE001
            last = str(e)
        time.sleep(min(4 * (attempt + 1), 20))
    raise RuntimeError(f"Overpass failed: {last!r}")


def geocode_area(name, city_hint):
    """Find an OSM area by name; return (osm_type, osm_id) or None.

    Prefers polygon results (relation/way) over points, and matches within the
    given city when possible.
    """
    q = urllib.parse.urlencode({
        "q": f"{name}, {city_hint}, Israel",
        "format": "json",
        "polygon_geojson": "0",
        "limit": "5",
        "addressdetails": "0",
    })
    try:
        results = _get(f"{NOMINATIM}?{q}")
    except Exception:
        return None
    time.sleep(1)  # Nominatim politeness (1 req/s)
    for r in results:
        if r.get("osm_type") in ("relation", "way"):
            return (r["osm_type"], int(r["osm_id"]))
    return None


def fetch_polygon(osm_type, osm_id):
    """Return the area's outer ring as [(lat, lon), ...], or None."""
    sel = f"{'rel' if osm_type == 'relation' else 'way'}({osm_id})"
    q = f"[out:json][timeout:60];{sel};out geom;"
    data = _overpass(q)
    for e in data.get("elements", []):
        if e.get("geometry"):
            return [(p["lat"], p["lon"]) for p in e["geometry"]]
        # relations: stitch the first closed outer way's geometry
        for m in e.get("members", []):
            if m.get("role") == "outer" and m.get("geometry"):
                return [(p["lat"], p["lon"]) for p in m["geometry"]]
    return None


def _pip(lat, lon, ring):
    inside, n, j = False, len(ring), len(ring) - 1
    for i in range(n):
        yi, xi = ring[i]
        yj, xj = ring[j]
        if ((xi > lon) != (xj > lon)) and (
            lat < (yj - yi) * (lon - xi) / (xj - xi) + yi
        ):
            inside = not inside
        j = i
    return inside


def _has_hebrew(s):
    return any("֐" <= c <= "׿" for c in s)


def _is_junk(name):
    if not name or len(name) > 24 or "," in name:
        return True
    return name.startswith(("כיכר", "ככר", "סמטת", "סמטה", "גשר", "מעבר", "מנהרת"))


def streets_in(ring):
    """Hebrew street names whose center falls inside the polygon ring."""
    lats = [p[0] for p in ring]
    lons = [p[1] for p in ring]
    pad = 0.001
    box = (min(lats) - pad, min(lons) - pad, max(lats) + pad, max(lons) + pad)
    s, w, n, e = box
    q = (f"[out:json][timeout:60];"
         f'way["highway"]["name"]({s},{w},{n},{e});out tags center;')
    out = set()
    for el in _overpass(q).get("elements", []):
        t = el.get("tags", {})
        name = t.get("name")
        c = el.get("center")
        if not name or not c or not _has_hebrew(name):
            continue
        if t.get("highway") in HW_SKIP or _is_junk(name):
            continue
        if _pip(c["lat"], c["lon"], ring):
            out.add(name)
    return sorted(out)


def convex_hull(points):
    pts = sorted(set(points))
    if len(pts) <= 2:
        return pts

    def cross(o, a, b):
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])

    lower = []
    for p in pts:
        while len(lower) >= 2 and cross(lower[-2], lower[-1], p) <= 0:
            lower.pop()
        lower.append(p)
    upper = []
    for p in reversed(pts):
        while len(upper) >= 2 and cross(upper[-2], upper[-1], p) <= 0:
            upper.pop()
        upper.append(p)
    return lower[:-1] + upper[:-1]


def resolve_areas(area_names, city_hint):
    """Turn typed area names into (polygon, facebook_areas).

    Returns (polygon, fb_areas) where polygon is [[lat,lng],...] (the convex
    hull over every resolved area) and fb_areas is the config.yaml
    `facebook_areas` dict. Returns (None, {}) if nothing resolved.
    """
    all_pts = []
    fb_areas = {}
    for name in area_names:
        print(f"  • resolving “{name}” on the map…", flush=True)
        hit = geocode_area(name, city_hint)
        ring = fetch_polygon(*hit) if hit else None
        if not ring:
            print(f"    ⚠ couldn't find “{name}” — skipping it.")
            continue
        all_pts.extend(ring)
        try:
            streets = streets_in(ring)
        except Exception as e:  # noqa: BLE001
            print(f"    ⚠ street lookup failed for “{name}” ({e}); "
                  f"keeping the area name only.")
            streets = []
        fb_areas[name] = {"aliases": [name], "streets": streets}
        print(f"    ✓ {name}: {len(streets)} streets")
    if not all_pts:
        return None, {}
    hull = [[round(lat, 6), round(lon, 6)] for lat, lon in convex_hull(all_pts)]
    return hull, fb_areas


# ── writers ──────────────────────────────────────────────────────────────────
def write_env(gmail_user, app_password):
    ENV_PATH.write_text(
        "# Created by the setup wizard. Keep this file private — it has your\n"
        "# Gmail App Password. It is gitignored and never uploaded.\n"
        f"GMAIL_USER={gmail_user}\n"
        f"GMAIL_APP_PASSWORD={app_password}\n",
        encoding="utf-8",
    )
    ENV_PATH.chmod(0o600)


def load_config():
    with open(CONFIG_PATH, encoding="utf-8") as f:
        return yaml.safe_load(f)


def write_config(cfg):
    with open(CONFIG_PATH, "w", encoding="utf-8") as f:
        f.write(
            "# Written by the setup wizard (tools/setup_wizard.py). Edit freely,\n"
            "# or re-run the wizard: .venv/bin/python -m tools.setup_wizard\n\n"
        )
        yaml.safe_dump(cfg, f, allow_unicode=True, sort_keys=False,
                       default_flow_style=False)


# ── main flow ────────────────────────────────────────────────────────────────
def run():
    print("\n" + "=" * 64)
    print("  apartment-finder-il-bot — personal setup")
    print("=" * 64)

    if ENV_PATH.exists() or _config_is_personalized():
        if not ask_yes("\nAlready set up. Reconfigure from scratch?",
                       default=False):
            print("Keeping your current settings. Nothing changed.")
            return 0

    # 1) Sender Gmail -----------------------------------------------------------
    print("\n[1/4] Email — who the alerts are sent FROM")
    print("  Alerts are sent from a Gmail account using a Gmail *App Password*")
    print("  (a 16-char code, NOT your normal password). Make one here:")
    print("    https://myaccount.google.com/apppasswords")
    print("    (needs 2-Step Verification turned on first)")
    gmail_user = ask_email("  Sender Gmail address")
    app_password = ask("  Gmail App Password (16 chars; input is saved, not shown)")
    app_password = app_password.replace(" ", "")

    # 2) Recipients -------------------------------------------------------------
    print("\n[2/4] Who should RECEIVE the alerts")
    print("  One or more addresses (comma separated). Can be the same Gmail or")
    print("  totally different people.")
    recipients = ask_emails("  Send alerts to")

    # 3) Rooms & price ----------------------------------------------------------
    print("\n[3/4] What you're looking for")
    rooms_min = ask_float("  Minimum rooms", 2.5)
    rooms_max = ask_float("  Maximum rooms", 4)
    price_min = ask_float("  Minimum rent (₪/month)", 4000)
    price_max = ask_float("  Maximum rent (₪/month)", 8500)

    # 4) Areas ------------------------------------------------------------------
    print("\n[4/4] Which areas (neighborhoods) do you want apartments in?")
    print("  Type neighborhood names in Hebrew, separated by commas.")
    print("  Example:  שכונת הראשונים, נחלת יצחק, הבורסה")
    city = ask("  Main city these are in", default=DEFAULT_CITY)
    yad2_id, madlan_url = CITY_TABLE.get(city, CITY_TABLE[DEFAULT_CITY])
    if city not in CITY_TABLE:
        print(f"  ⚠ “{city}” isn't in the built-in city list; scoping Yad2/Madlan")
        print(f"    to {DEFAULT_CITY}. The map area below still filters precisely,")
        print(f"    but for best coverage set yad2_city_id + madlan_url in")
        print(f"    config.yaml by hand later.")

    raw = ask("  Area names (comma separated)",
              default="שכונת הראשונים, נחלת יצחק, הבורסה")
    area_names = [a.strip() for a in raw.split(",") if a.strip()]

    print("\n  Looking up your areas on OpenStreetMap (needs internet)…")
    try:
        polygon, fb_areas = resolve_areas(area_names, city)
    except Exception as e:  # noqa: BLE001
        print(f"  ⚠ area lookup failed ({e}).")
        polygon, fb_areas = None, {}

    if not polygon:
        print("\n  Couldn't resolve those areas online.")
        if ask_yes("  Use the built-in Ramat Gan area instead so setup finishes?",
                   default=True):
            base = load_config()
            polygon = FALLBACK_POLYGON
            fb_areas = base.get("facebook_areas", {})
        else:
            print("  Aborting — re-run when you're online.")
            return 1

    # Assemble config (preserve the shipped FB group URLs + knobs) --------------
    base = load_config()
    cfg = {
        "rooms_min": rooms_min,
        "rooms_max": rooms_max,
        "price_min": price_min,
        "price_max": price_max,
        "yad2_city_id": yad2_id,
        "madlan_url": madlan_url,
        "polygon": polygon,
        "sources": base.get("sources", {
            "yad2": True, "madlan": True,
            "facebook_marketplace": False, "facebook_groups": True,
        }),
        "facebook_groups": base.get("facebook_groups", []),
        "facebook_marketplace_url": base.get("facebook_marketplace_url", ""),
        "facebook_street_filter": base.get("facebook_street_filter", True),
        "facebook_min_posts_per_group": base.get("facebook_min_posts_per_group", 30),
        "facebook_max_scrolls": base.get("facebook_max_scrolls", 40),
        "facebook_group_pause_ms": base.get("facebook_group_pause_ms", 5000),
        "facebook_areas": fb_areas,
        "email_to": recipients,
    }

    write_env(gmail_user, app_password)
    write_config(cfg)

    print("\n" + "=" * 64)
    print("  ✓ Setup complete.")
    print(f"    Sending from : {gmail_user}")
    print(f"    Alerts to    : {', '.join(recipients)}")
    print(f"    Rooms        : {rooms_min:g}–{rooms_max:g}")
    print(f"    Rent         : ₪{int(price_min):,}–₪{int(price_max):,}")
    print(f"    Areas        : {', '.join(fb_areas.keys()) or 'default'}")
    print("    Wrote .env and config.yaml")
    print("=" * 64 + "\n")
    return 0


def _config_is_personalized():
    """True once email_to no longer holds only the shipped placeholder."""
    try:
        cfg = load_config()
    except Exception:
        return False
    to = cfg.get("email_to") or []
    if isinstance(to, str):
        to = [to]
    placeholders = {"you@example.com", "you@gmail.com", ""}
    return any(a not in placeholders for a in to)


def is_configured():
    """Setup is done when .env exists AND config has real recipients."""
    return ENV_PATH.exists() and _config_is_personalized()


if __name__ == "__main__":
    raise SystemExit(run())
