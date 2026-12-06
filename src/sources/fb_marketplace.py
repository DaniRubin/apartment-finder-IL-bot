"""Facebook Marketplace source (best-effort — see fb_common.py caveat).

Opens your pre-filtered Marketplace search URL in a logged-in session, scrolls
a little, and scrapes the visible listing cards. Marketplace has no public API
and its markup changes frequently, so parsing is defensive and may return
nothing when FB changes layout.
"""

import re

from playwright.sync_api import sync_playwright

from ..geo import point_in_polygon
from ..listing import Listing
from . import fb_common

ITEM_RE = re.compile(r"/marketplace/item/(\d+)")


def fetch(cfg):
    url = cfg.get("facebook_marketplace_url", "")
    if not url or "REPLACE" in url:
        return []

    results = []
    with sync_playwright() as p:
        browser, context = fb_common.new_context(p)
        try:
            page = context.new_page()
            page.goto(url, wait_until="domcontentloaded", timeout=45000)
            page.wait_for_timeout(4000)
            # Gentle scroll to load a couple screens of cards.
            for _ in range(3):
                page.mouse.wheel(0, 2000)
                page.wait_for_timeout(1500)

            anchors = page.query_selector_all("a[href*='/marketplace/item/']")
            seen_ids = set()
            for a in anchors:
                href = a.get_attribute("href") or ""
                m = ITEM_RE.search(href)
                if not m:
                    continue
                item_id = m.group(1)
                if item_id in seen_ids:
                    continue
                seen_ids.add(item_id)

                text = (a.inner_text() or "").strip()
                price = fb_common.parse_price(text)
                rooms = fb_common.parse_rooms(text)

                if price is not None and not (
                    cfg["price_min"] <= price <= cfg["price_max"]
                ):
                    continue
                if rooms is not None and not (
                    cfg["rooms_min"] <= rooms <= cfg["rooms_max"]
                ):
                    continue
                # Best-effort geo gate (cards have no coords): keep only cards
                # that name a target neighborhood or a street inside one. A
                # target match wins over any city name, so multi-city areas
                # (נחלת יצחק = Tel Aviv) aren't dropped. Marketplace card text is
                # terse — if this over-filters, set facebook_street_filter:false.
                hood = fb_common.match_area(text, cfg)
                if hood == "":
                    continue

                results.append(
                    Listing(
                        source="fb_marketplace",
                        id=item_id,
                        url=f"https://www.facebook.com/marketplace/item/{item_id}",
                        title=text.split("\n")[0][:120] or "Marketplace listing",
                        price=price,
                        rooms=rooms,
                        address=hood if hood and hood != "in-area" else "",
                        raw={
                            "text": text,
                            "agency": fb_common.from_agency(text),
                            "content_key": fb_common.content_key(text),
                        },
                    )
                )
        finally:
            context.close()
            browser.close()

    # Marketplace cards rarely expose coords; polygon filtering is best handled
    # by the location filter already baked into your Marketplace search URL.
    return results


# point_in_polygon imported to keep a single geo entrypoint if coords appear.
_ = point_in_polygon
