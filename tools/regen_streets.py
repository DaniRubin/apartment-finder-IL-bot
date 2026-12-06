#!/usr/bin/env python3
"""Regenerate the `facebook_areas` street catalog from OpenStreetMap.

Why this exists
---------------
Facebook posts carry no coordinates, so apartment-finder geo-filters FB posts by
matching street / neighborhood NAMES (see src/sources/fb_common.py). This script
pulls the real street list for each target neighborhood straight from OSM so the
catalog stays accurate without hand-maintaining it.

How it works
------------
1. For each neighborhood in AREAS, fetch its polygon geometry from OSM
   (Overpass `out geom`).
2. Fetch every named `highway` way in a bounding box around all the polygons.
3. Assign each street to a neighborhood by point-in-polygon on the way's
   center, dropping big highways and descriptive junk labels.
4. Print a ready-to-paste `facebook_areas:` YAML block AND a convex-hull
   `polygon:` block (the Yad2 search area covering all neighborhoods).

Usage
-----
    .venv/bin/python tools/regen_streets.py              # print YAML to stdout
    .venv/bin/python tools/regen_streets.py > areas.yaml # capture it

Then paste the blocks into config.yaml. Nothing is written automatically — you
review first. Requires network access to Overpass (retry a minute later if it
returns 502 "at capacity").

Editing the target areas
------------------------
Change AREAS below. Each entry maps an OSM way id (the neighborhood polygon) to
the display name + the aliases people type on Facebook. Find a neighborhood's
way id at https://www.openstreetmap.org (search it, open the "way", read the id)
or via an Overpass `place` query.
"""

import json
import sys
import time
import urllib.parse
import urllib.request

# neighborhood OSM way-id -> (display name, [aliases people type on FB])
AREAS = {
    797594603: ("הראשונים", ["הראשונים", "שכונת הראשונים", "שיכון הראשונים"]),
    721022542: ("חרוזים", ["חרוזים", "שכונת החרוזים", "נווה חרוזים"]),
    819219038: ("נחלת יצחק", ["נחלת יצחק", "נחלת יצחק תל אביב"]),
    720020257: ("הבורסה", ["הבורסה", "בורסה", "אזור הבורסה"]),
}

# Order neighborhoods appear in the printed YAML.
ORDER = ["הראשונים", "חרוזים", "נחלת יצחק", "הבורסה"]

ENDPOINTS = [
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
]
UA = "apartment-finder/1.0 (personal OSM street extract)"

# Highways that are through-routes, not residential addresses people live on.
HW_SKIP = {"motorway", "trunk", "motorway_link", "trunk_link"}


def overpass(query, tries=8):
    """POST an Overpass QL query, retrying across mirrors with backoff."""
    data = urllib.parse.urlencode({"data": query}).encode()
    last = None
    for attempt in range(tries):
        ep = ENDPOINTS[attempt % len(ENDPOINTS)]
        req = urllib.request.Request(ep, data=data, headers={"User-Agent": UA})
        try:
            with urllib.request.urlopen(req, timeout=50) as r:
                body = r.read()
            if body[:1] in (b"{", b"["):
                return json.loads(body)
            last = body[:200]
        except Exception as e:  # noqa: BLE001 — network flakiness is expected
            last = str(e)
        wait = min(5 * (attempt + 1), 30)
        print(f"  [overpass] retry {attempt + 1}/{tries} in {wait}s ({ep})",
              file=sys.stderr)
        time.sleep(wait)
    raise RuntimeError(f"Overpass failed after {tries} tries: {last!r}")


def fetch_polygons():
    """Return {way_id: [(lat, lon), ...]} for each AREAS polygon."""
    ids = ";".join(f"way({wid})" for wid in AREAS)
    q = f"[out:json][timeout:60];({ids};);out geom;"
    data = overpass(q)
    out = {}
    for e in data.get("elements", []):
        if e.get("id") in AREAS and e.get("geometry"):
            out[e["id"]] = [(p["lat"], p["lon"]) for p in e["geometry"]]
    missing = set(AREAS) - set(out)
    if missing:
        print(f"  [warn] no geometry for way ids: {sorted(missing)}",
              file=sys.stderr)
    return out


def bbox(polys, pad=0.001):
    lats = [p[0] for ring in polys.values() for p in ring]
    lons = [p[1] for ring in polys.values() for p in ring]
    return (min(lats) - pad, min(lons) - pad, max(lats) + pad, max(lons) + pad)


def fetch_streets(box):
    s, w, n, e = box
    q = (f"[out:json][timeout:60];"
         f'way["highway"]["name"]({s},{w},{n},{e});out tags center;')
    return overpass(q).get("elements", [])


def pip(lat, lon, ring):
    """Ray-casting point-in-polygon. ring is [(lat, lon), ...]."""
    inside = False
    n = len(ring)
    j = n - 1
    for i in range(n):
        yi, xi = ring[i]
        yj, xj = ring[j]
        if ((xi > lon) != (xj > lon)) and (
            lat < (yj - yi) * (lon - xi) / (xj - xi) + yi
        ):
            inside = not inside
        j = i
    return inside


def is_junk(name):
    """Drop descriptive labels, plazas, bridges, alley/underpass clutter."""
    if not name or len(name) > 24 or "," in name:
        return True
    prefixes = ("כיכר", "ככר", "סמטת", "סמטה", "גשר", "מעבר", "מנהרת")
    return name.startswith(prefixes)


def has_hebrew(s):
    return any("֐" <= c <= "׿" for c in s)


def classify(streets, polys):
    """{display_name: sorted[str]} of streets whose center falls in each poly."""
    by_id = {wid: set() for wid in polys}
    for el in streets:
        t = el.get("tags", {})
        name = t.get("name")
        c = el.get("center")
        if not name or not c or not has_hebrew(name):
            continue
        if t.get("highway") in HW_SKIP or is_junk(name):
            continue
        for wid, ring in polys.items():
            if pip(c["lat"], c["lon"], ring):
                by_id[wid].add(name)
                break
    return {AREAS[wid][0]: sorted(s) for wid, s in by_id.items()}


def convex_hull(points):
    """Andrew's monotone chain over (lat, lon) points."""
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


def yaml_name(s):
    return f"'{s}'" if ('"' in s or ":" in s) else s


def main():
    print("Fetching neighborhood polygons from OSM...", file=sys.stderr)
    polys = fetch_polygons()
    if not polys:
        print("No polygons fetched — aborting.", file=sys.stderr)
        return 1

    print("Fetching streets in bounding box...", file=sys.stderr)
    streets = fetch_streets(bbox(polys))
    by_hood = classify(streets, polys)

    for hood, lst in by_hood.items():
        print(f"  {hood}: {len(lst)} streets", file=sys.stderr)

    # ── facebook_areas block ──
    print("facebook_areas:")
    for hood in ORDER:
        _wid = next((w for w, (n, _) in AREAS.items() if n == hood), None)
        aliases = AREAS[_wid][1] if _wid else [hood]
        print(f"  {hood}:")
        print(f"    aliases: [{', '.join(aliases)}]")
        print("    streets:")
        for st in by_hood.get(hood, []):
            print(f"      - {yaml_name(st)}")

    # ── polygon (Yad2 search area = hull over all neighborhoods) ──
    hull = convex_hull([p for ring in polys.values() for p in ring])
    print("\n# Yad2 search polygon (convex hull over all neighborhoods):")
    print("polygon:")
    for lat, lon in hull:
        print(f"  - [{lat:.6f}, {lon:.6f}]")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
