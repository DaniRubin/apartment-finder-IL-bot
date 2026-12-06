"""Madlan.co.il rental source (browser-driven).

Madlan sits behind BOTH Cloudflare and PerimeterX, which is far more aggressive
than Yad2's Radware: a plain HTTP request — and even a vanilla headless
Chromium — is served a 403 + JS/captcha challenge, not the page. The site only
renders for a *real* Chrome (Playwright `channel="chrome"`) running against a
PERSISTENT user-data profile, so the bot-clearance cookie survives between runs
and we don't re-fight the challenge every hour.

Once the page renders, Madlan loads its results via a GraphQL endpoint
(POST https://www.madlan.co.il/api2, operationName "searchPoi"). The response
carries the COMPLETE, structured listing set — no DOM scraping needed:

    data.searchPoiV2.poi[] -> {
        id, locationPoint.{lat,lng}, price, beds (rooms), floor, area,
        address, addressDetails.{city, streetName, streetNumber, neighbourhood},
        images[].imageUrl
    }

We load the city rentals search URL, let Chrome pass the challenge, gently
scroll the results column so the SPA fetches every page of `searchPoi`, and
collect the union of all poi items seen (deduped by id). Like Yad2, the search
is scoped by city/price/rooms only, so we fetch the whole city and filter by
polygon client-side.

This is UNOFFICIAL and can break if Madlan changes the query shape or tightens
the bot wall. If results go empty, run with headless=False and watch whether the
challenge clears; if the shape changed, inspect a live `api2` searchPoi response.

Confirmed item shape (2026): see docstring above.
"""

import json
from pathlib import Path

from playwright.sync_api import TimeoutError as PWTimeout
from playwright.sync_api import sync_playwright

from ..geo import point_in_polygon
from ..listing import Listing

# Persistent Chrome profile so the Cloudflare/PerimeterX clearance cookie is
# reused across runs (same idea as the saved FB session). Gitignored.
PROFILE_DIR = Path(__file__).resolve().parent.parent.parent / "madlan_profile"

# Relative image paths (e.g. "bulletins/1_salon-...jpg") hang off this CDN.
IMG_CDN = (
    "https://images2.madlan.co.il/"
    "t:nonce:v=5;resize:height=800;convert:type=webp/"
)


def _default_url():
    """Madlan rentals search for Ramat Gan (whole city; filtered by polygon)."""
    return (
        "https://www.madlan.co.il/for-rent/"
        "%D7%A8%D7%9E%D7%AA-%D7%92%D7%9F-%D7%99%D7%A9%D7%A8%D7%90%D7%9C"
    )


def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _image_url(images):
    """First image's absolute CDN URL, or '' if none."""
    if not images:
        return ""
    rel = (images[0] or {}).get("imageUrl") or ""
    if not rel:
        return ""
    return rel if rel.startswith("http") else IMG_CDN + rel


def _parse_poi(p):
    """Turn one searchPoi `poi` item into a Listing (None on bad shape)."""
    try:
        if p.get("type") != "bulletin" and p.get("dealType") != "unitRent":
            # defensive: skip non-rental POIs (projects, etc.) if any slip in
            return None
        pid = str(p.get("id") or "")
        if not pid:
            return None

        pt = p.get("locationPoint", {}) or {}
        lat = _num(pt.get("lat"))
        lng = _num(pt.get("lng"))

        price = _num(p.get("price"))
        rooms = _num(p.get("beds"))

        address = p.get("address") or ""
        if not address:
            ad = p.get("addressDetails", {}) or {}
            parts = [ad.get("streetName"), ad.get("streetNumber"), ad.get("city")]
            address = " ".join(str(x) for x in parts if x)

        return Listing(
            source="madlan",
            id=pid,
            url=f"https://www.madlan.co.il/listings/{pid}",
            title=address or "Madlan rental",
            price=price,
            rooms=rooms,
            lat=lat,
            lng=lng,
            address=address,
            image=_image_url(p.get("images")),
            raw=p,
        )
    except Exception:
        return None


def _grab_pois(cfg, max_scrolls=40):
    """Open the search page in real Chrome and harvest all searchPoi items.

    We attach a response listener that accumulates every `searchPoiV2.poi` item
    the SPA fetches (deduped by id), then scroll the results column to make it
    page through. We stop when the unique count stops growing or we hit
    max_scrolls.
    """
    url = cfg.get("madlan_url") or _default_url()
    by_id = {}

    def on_response(resp):
        try:
            if "/api2" not in resp.url:
                return
            if "searchPoi" not in (resp.request.post_data or ""):
                return
            poi = (
                json.loads(resp.body())
                .get("data", {})
                .get("searchPoiV2", {})
                .get("poi")
            )
            if poi:
                for it in poi:
                    if isinstance(it, dict) and it.get("id"):
                        by_id[it["id"]] = it
        except Exception:
            pass  # ignore any non-JSON / unexpected body

    PROFILE_DIR.mkdir(exist_ok=True)
    with sync_playwright() as p:
        # channel="chrome" => real Chrome; headless Chromium gets 403'd.
        ctx = p.chromium.launch_persistent_context(
            str(PROFILE_DIR),
            headless=False,  # headless is 403'd by PerimeterX; must be real Chrome
            channel="chrome",
            locale="he-IL",
            viewport={"width": 1400, "height": 1200},
            # Park the window far off-screen so the 4x/day scan doesn't steal
            # focus or flash a visible browser. It still renders (required to
            # pass the bot wall) — it's just positioned where you won't see it.
            args=["--window-position=-2400,-2400", "--window-size=1400,1200"],
        )
        try:
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            page.on("response", on_response)
            try:
                page.goto(url, wait_until="domcontentloaded", timeout=60000)
            except PWTimeout:
                pass
            # Wait for the bot challenge to clear (title flips off "Madlan").
            for _ in range(20):
                page.wait_for_timeout(2000)
                if page.title() != "Madlan":
                    break

            # Scroll the results column so the SPA fetches every page. Stop
            # once the unique-id count holds steady across a few scrolls.
            stable = 0
            last = -1
            for _ in range(max_scrolls):
                page.mouse.wheel(0, 3500)
                page.wait_for_timeout(1000)
                now = len(by_id)
                if now == last:
                    stable += 1
                    if stable >= 4:
                        break
                else:
                    stable = 0
                    last = now
            page.wait_for_timeout(2000)
        finally:
            ctx.close()

    return list(by_id.values())


def fetch(cfg):
    """Return Madlan listings matching rooms/price and inside the polygon."""
    pois = _grab_pois(cfg)

    results = []
    for p in pois:
        l = _parse_poi(p)
        if not l:
            continue
        if l.rooms is not None and not (
            cfg["rooms_min"] <= l.rooms <= cfg["rooms_max"]
        ):
            continue
        if l.price is not None and not (
            cfg["price_min"] <= l.price <= cfg["price_max"]
        ):
            continue
        if l.lat is not None and l.lng is not None:
            if not point_in_polygon(l.lat, l.lng, cfg["polygon"]):
                continue
        results.append(l)
    return results
