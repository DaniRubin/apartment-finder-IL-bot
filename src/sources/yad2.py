"""Yad2 rental source (browser-driven).

Yad2 sits behind Radware Bot Manager, so a plain HTTP request is served a
captcha page, not JSON. We load a normal Yad2 search URL in a real headless
browser (Chromium via Playwright), let it pass the bot challenge, and read the
COMPLETE server-rendered results list from the page's Next.js data blob:

    document.getElementById('__NEXT_DATA__')
        -> props.pageProps.feed.yad2[]        (organic listings, 40/page)
        -> props.pageProps.feed.pagination    ({total, totalPages})

We page through with `&page=N` (fresh browser context per page — see
_grab_listings for why) and dedupe by token. The earlier approach read the map
feed (realestate-feed/rent/map), but that is capped at ~200 markers region-wide
and collapses dense areas into clusters, so it MISSED most listings. The SSR
list is the full set. The list ignores bBox, so we fetch the whole city and
filter by polygon client-side.

This is UNOFFICIAL and can break if Yad2 changes the page data shape. If results
go empty, inspect __NEXT_DATA__ on a live rentals search page.

Confirmed item shape (2026) — a superset of the old marker shape:
    token, price, additionalDetails.roomsCount,
    address.coords.{lat,lon}, address.{street,house,city}.text,
    metaData.coverImage
"""

import json

from playwright.sync_api import TimeoutError as PWTimeout
from playwright.sync_api import sync_playwright

from ..geo import point_in_polygon
from ..listing import Listing

UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0 Safari/537.36"
)


def _base_url(cfg):
    """Build the Yad2 rentals search URL for the whole city.

    We read the server-rendered results LIST (not the map feed), which is
    complete and paginated. The list is scoped by city/price/rooms only — it
    ignores any bBox — so we fetch the full city list and filter by polygon
    client-side after. Pagination is `&page=N` appended to this base.
    """
    city = cfg.get("yad2_city_id", 8600)
    return (
        "https://www.yad2.co.il/realestate/rent"
        f"?city={city}"
        f"&minPrice={cfg['price_min']}&maxPrice={cfg['price_max']}"
        f"&minRooms={cfg['rooms_min']}&maxRooms={cfg['rooms_max']}"
    )


def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _text(node):
    """Yad2 nests display strings as {'text': '...'}; pull it safely."""
    if isinstance(node, dict):
        return node.get("text") or ""
    return node or ""


def _parse_marker(m):
    try:
        token = str(m.get("token") or m.get("orderId"))
        addr = m.get("address", {}) or {}
        coords = addr.get("coords", {}) or {}
        lat = _num(coords.get("lat"))
        lng = _num(coords.get("lon") or coords.get("lng"))

        price = _num(m.get("price"))

        details = m.get("additionalDetails", {}) or {}
        rooms = _num(details.get("roomsCount"))

        house = addr.get("house", {}) or {}
        street = _text(addr.get("street"))
        number = house.get("number") if isinstance(house, dict) else None
        city = _text(addr.get("city"))
        address = " ".join(str(x) for x in [street, number, city] if x)

        meta = m.get("metaData", {}) or {}
        image = meta.get("coverImage") or (meta.get("images") or [""])[0]

        return Listing(
            source="yad2",
            id=token,
            url=f"https://www.yad2.co.il/realestate/item/{token}",
            title=address or "Yad2 rental",
            price=price,
            rooms=rooms,
            lat=lat,
            lng=lng,
            address=address,
            image=image,
            raw=m,
        )
    except Exception:
        return None


def _read_feed(page):
    """Pull props.pageProps.feed out of the page's __NEXT_DATA__ blob."""
    raw = page.evaluate(
        "() => {const e = document.getElementById('__NEXT_DATA__');"
        " return e ? e.textContent : null;}"
    )
    if not raw:
        return None
    try:
        return json.loads(raw)["props"]["pageProps"]["feed"]
    except (KeyError, ValueError, TypeError):
        return None


def _grab_markers(cfg, max_pages=30):
    """Page through the SSR results list and return all organic listings.

    One fresh browser CONTEXT per page: Yad2 redirects page 1 to a slug URL,
    after which the SPA router hijacks `?page=N` and returns an empty feed. A
    cold context hitting `?page=N` directly renders correctly. A short retry
    loop covers the occasional Radware challenge on a cold load. Dedupe by token
    (sponsored buckets repeat; organic can rarely overlap across pages).
    """
    base = _base_url(cfg)
    by_token = {}

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            page_num, total_pages = 1, 1
            while page_num <= total_pages and page_num <= max_pages:
                url = base + (f"&page={page_num}" if page_num > 1 else "")
                feed = None
                for _ in range(4):  # retry cold-load Radware challenge
                    ctx = browser.new_context(locale="he-IL", user_agent=UA)
                    page = ctx.new_page()
                    try:
                        page.goto(url, wait_until="domcontentloaded", timeout=60000)
                    except PWTimeout:
                        pass
                    page.wait_for_timeout(3500)
                    feed = _read_feed(page)
                    ctx.close()
                    if feed and feed.get("yad2"):
                        break
                if not (feed and feed.get("yad2")):
                    break  # no more results (or persistent challenge) -> stop
                for item in feed["yad2"]:  # organic bucket only
                    if isinstance(item, dict) and item.get("token"):
                        by_token[item["token"]] = item
                total_pages = (feed.get("pagination") or {}).get(
                    "totalPages", page_num
                )
                page_num += 1
        finally:
            browser.close()

    return list(by_token.values())


def fetch(cfg):
    """Return Yad2 listings matching rooms/price and inside the polygon."""
    markers = _grab_markers(cfg)

    results = []
    for m in markers:
        l = _parse_marker(m)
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
