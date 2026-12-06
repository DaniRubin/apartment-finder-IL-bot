"""Facebook group posts source (best-effort — see fb_common.py caveat).

Scans the feed of each configured rental group for recent posts, pulls price
and room count from the post text, and treats each post as a candidate
listing. Group posts are free text with no structured location; we apply a
best-effort street-name filter (fb_common.street_in_polygon) when enabled.

FB renders feed items lazily: a `[role=article]` is EMPTY until scrolled into
view, and its text is wrapped in author/timestamp/image-alt/comment chrome.
_clean_post_text strips that chrome, and we require a real rental signal
(the Hebrew 'להשכרה' or a price+rooms pair) before treating a post as a
listing — otherwise usernames and chatter leak through as false positives.
"""

import hashlib
import re

from playwright.sync_api import sync_playwright

from ..listing import Listing
from . import fb_common

# Unicode directional marks FB sprinkles into text (RLM/LRM/RLE/PDF/etc.).
_BIDI = "‎‏‪‫‬‭‮⁦⁧⁨⁩"

# FB chrome / noise lines to drop from a post body before parsing. Anchored
# forms (^...$) match a whole line; the timestamp forms match relative dates
# ('לפני 4 שעות', '4 שעות', 'אתמול') and absolute ones ('5 באוקטובר ...').
_NOISE_RE = re.compile(
    r"(ייתכן שזו תמונה|אין תיאור זמין|פוסט משותף|פוסט ששותף|תגובות נוספות"
    r"|צפייה ב|השארת תגובה|^השב$|^שיתוף$|^מעקב$|^עוד$|^\d+:\d+ / \d+:\d+$"
    r"|^\+\d+$|^·$|^\d+$"
    r"|^לפני .*(דקות|שעות|שעה|ימים|יום|שבוע|חודש)"
    r"|^\d+ (דקות|שעות|שעה|ימים|יום|שבוע|חודשים?)$"
    r"|^אתמול$|^היום$"
    r"|^\d+ ב(ינואר|פברואר|מרץ|אפריל|מאי|יוני|יולי|אוגוסט|ספטמבר|אוקטובר|נובמבר|דצמבר))"
)
# A post is a real rental OFFER only if it says so. 'דירה'/'דירת' alone also
# appear in questions and chatter ("מישהו קנה דירה ב...?"), so we require an
# explicit for-rent verb.
_RENTAL_RE = re.compile(r"להשכרה|להשכיר|מושכרת|to let|for rent", re.IGNORECASE)

# Seeker posts ("we're LOOKING FOR an apartment to rent") also contain
# 'להשכרה'. Drop a post that signals searching rather than offering.
_SEEKER_RE = re.compile(r"מחפש(?:ים|ת)?|דרושה?\b|looking for|wanted")

# A street name mentioned in the post body, for the title. "ברחוב X" — we take
# just the street word(s), stopping at connectors (עם/ליד/...) so we don't bleed
# "ביאליק עם מרפסת" into the street. A name can be two words (e.g. "אבא הלל").
_STREET_STOP = r"עם|ליד|עד|של|קומה|בקומה|כולל|במחיר|החל|מיידי|מרוהט|משופץ|חדש"
_STREET_RE = re.compile(
    r"ברחוב\s+((?!(?:%s)\b)[֐-׿\"'׳״]{2,}"
    r"(?:\s+(?!(?:%s)\b)[֐-׿\"'׳״]{2,})?)" % (_STREET_STOP, _STREET_STOP)
)


def _make_title(text, price, rooms, hood):
    """Build an indicative FB title: rooms · price · location.

    The raw first line of a FB post is often a name or bare 'להשכרה', which is
    useless in the digest. Instead we compose a human title from the structured
    signals we parsed (rooms / price / neighborhood / street), falling back to a
    short cleaned snippet when little is known so the row is never empty.
    """
    bits = []
    if rooms:
        bits.append(f"{rooms:g} חד׳")
    if price:
        bits.append(f"₪{int(price):,}")

    # Location: a named street beats the neighborhood; else the hood.
    where = ""
    m = _STREET_RE.search(text)
    if m:
        where = "רח׳ " + m.group(1).strip()
    elif hood and hood != "in-area":
        where = hood
    if where:
        bits.append(where)

    title = " · ".join(bits)

    # If we have little structured info, append a cleaned snippet of the body so
    # the title still conveys what the post is (strip the leading 'להשכרה' and
    # junk chars first). Keeps the row meaningful for terse posts.
    if len(bits) < 2:
        snippet = " ".join(text.split())
        snippet = re.sub(r"^(?:[^\w֐-׿]+|להשכרה\s*)+", "", snippet)[:55]
        title = f"{title} · {snippet}".strip(" ·") if title else snippet
    return (title or "דירה להשכרה")[:120]


def _post_id(text, href):
    """Stable id for a post: prefer the permalink, else hash the text."""
    if href:
        return href
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:16]


def _post_image(art):
    """Largest content image in a post (the apartment photo), or '' if none.

    FB posts contain several <img>: tiny avatars/reaction emoji AND the real
    photo(s). We keep only images FB actually rendered at >=200px on BOTH axes
    (filters out avatars/icons) and served from its content CDN (fbcdn), then
    pick the biggest by rendered area.
    """
    try:
        return art.evaluate(
            """el => {
              const imgs = [...el.querySelectorAll('img')]
                .filter(im => im.naturalWidth >= 200 && im.naturalHeight >= 200
                              && /fbcdn\\.net/.test(im.src || ''))
                .map(im => ({a: im.naturalWidth * im.naturalHeight, src: im.src}));
              if (!imgs.length) return '';
              imgs.sort((x, y) => y.a - x.a);
              return imgs[0].src;
            }"""
        ) or ""
    except Exception:
        return ""


def _clean_post_text(raw):
    """Strip FB chrome (author, timestamps, image alts, comments) from a post.

    The post body is the lines between the author/timestamp header and the
    first comment. We drop known-noise lines and the leading author line.
    """
    trans = {ord(c): None for c in _BIDI}
    lines = [ln.translate(trans).strip() for ln in (raw or "").splitlines()]
    kept = []
    for ln in lines:
        if not ln:
            continue
        if _NOISE_RE.search(ln):
            continue
        kept.append(ln)
    # First kept line is almost always the author name; drop it.
    if kept:
        kept = kept[1:]
    return "\n".join(kept).strip()


def _harvest_posts(page, min_posts, max_scrolls):
    """Incrementally collect raw post texts while scrolling the feed.

    Facebook VIRTUALIZES the feed: as you scroll, posts that leave the viewport
    are removed from the DOM, so reading `[role=article]` only ONCE at the end
    caps you at the ~10-15 posts currently rendered. Instead we read after every
    scroll step and accumulate de-duplicated raw texts, scrolling until we've
    gathered `min_posts` distinct posts, the feed stops growing, or we hit
    `max_scrolls`.
    """
    seen = set()
    raws = []  # list of (raw_text, permalink_or_empty, image_or_empty)
    stale_rounds = 0
    for _ in range(max_scrolls):
        for art in page.query_selector_all("div[role='article']"):
            try:
                raw = (art.inner_text() or "").strip()
            except Exception:
                continue  # node detached mid-read
            if len(raw) < 40:
                continue
            # Dedupe on a hash of the FULL body, not a prefix: every article's
            # inner_text starts with the same group chrome ("מספר ההתראות…"),
            # so a prefix key would collapse distinct posts into one.
            key = hashlib.sha1(raw.encode("utf-8")).hexdigest()
            if key in seen:
                continue
            seen.add(key)
            # Grab the post permalink + cover image NOW, while we still hold the
            # element — the node is discarded after harvest (feed virtualization).
            href = ""
            try:
                link = art.query_selector(
                    "a[href*='/groups/'][href*='/posts/'], "
                    "a[href*='/permalink/']")
                if link:
                    href = (link.get_attribute("href") or "").split("?")[0]
                    if href.startswith("/"):
                        href = "https://www.facebook.com" + href
            except Exception:
                pass
            image = _post_image(art)
            raws.append((raw, href, image))
        if len(raws) >= min_posts:
            break
        before = len(raws)
        # Two big wheel pushes + a settle; FB loads the next batch lazily and
        # sometimes needs a moment, so a single stale round is not "the end".
        page.mouse.wheel(0, 3000)
        page.wait_for_timeout(1200)
        page.mouse.wheel(0, 3000)
        page.wait_for_timeout(2600)
        if len(raws) == before:
            stale_rounds += 1
            if stale_rounds >= 8:  # ~8 dead scrolls in a row => real end
                break
        else:
            stale_rounds = 0
    return raws


class LoginWall(Exception):
    """Raised when Facebook redirects us to the login/checkpoint wall."""


def _check_login_wall(page):
    """Raise LoginWall if the current page is FB's login/checkpoint screen.

    A dead session silently returns 0 posts, which looks identical to "nothing
    matched". We detect the wall explicitly so the run reports it loudly and the
    user knows to re-run the login, instead of trusting an empty report.
    """
    if "/login" in page.url or "/checkpoint" in page.url:
        raise LoginWall(page.url)


def _scan_group(page, url, cfg):
    page.goto(url, wait_until="domcontentloaded", timeout=45000)
    page.wait_for_timeout(6000)
    _check_login_wall(page)

    min_posts = int(cfg.get("facebook_min_posts_per_group", 50))
    max_scrolls = int(cfg.get("facebook_max_scrolls", 40))
    raws = _harvest_posts(page, min_posts, max_scrolls)

    out = []
    seen_ids = set()
    for raw, href, image in raws:
        text = _clean_post_text(raw)
        if not text or not _RENTAL_RE.search(text):
            continue
        if _SEEKER_RE.search(text):  # someone looking, not offering
            continue

        # Best-effort geo gate FIRST — it's the primary signal. Posts have no
        # coords, so keep only ones that name a target neighborhood (by alias)
        # OR a street inside one. A target match wins over any other-city
        # mention, so נחלת יצחק (Tel Aviv) and the RG/TA-straddling הבורסה
        # survive. hood == "" means "configured filter, nothing in-area" -> drop.
        hood = fb_common.match_area(text, cfg)
        if hood == "":
            continue

        price = fb_common.parse_price(text)
        rooms = fb_common.parse_rooms(text)

        # Price is OPTIONAL on Facebook: many genuine in-area offers say
        # "לפרטים בפרטי" with no number. We drop a post ONLY if it states a
        # price that's out of range; an unknown price on an in-area rental
        # offer is kept (flagged downstream by price=None). Same for rooms.
        if price is not None and not (
            cfg["price_min"] <= price <= cfg["price_max"]
        ):
            continue
        if rooms is not None and not (
            cfg["rooms_min"] <= rooms <= cfg["rooms_max"]
        ):
            continue

        # href was captured during harvest (the DOM node is gone now).
        pid = _post_id(text, href)
        if pid in seen_ids:  # scrolling can surface the same article twice
            continue
        seen_ids.add(pid)

        out.append(
            Listing(
                source="fb_groups",
                id=pid,
                url=href or url,
                title=_make_title(text, price, rooms, hood),
                price=price,
                rooms=rooms,
                image=image,
                address=hood if hood and hood != "in-area" else "",
                raw={
                    "text": text[:500],
                    "group": url,
                    "agency": fb_common.from_agency(text),
                    "content_key": fb_common.content_key(text),
                },
            )
        )
    return out


def fetch(cfg):
    groups = [
        g for g in (cfg.get("facebook_groups") or []) if "REPLACE" not in g
    ]
    if not groups:
        return []

    # Pause between groups so a 15-group deep scan doesn't look like a bot and
    # trip Facebook's automation defenses (which silently kill the session).
    pause_ms = int(cfg.get("facebook_group_pause_ms", 5000))

    results = []
    with sync_playwright() as p:
        browser, context = fb_common.new_context(p)
        try:
            page = context.new_page()
            for i, url in enumerate(groups):
                try:
                    got = _scan_group(page, url, cfg)
                    results.extend(got)
                    print(f"  [fb_groups] {url.rstrip('/').split('/')[-1]}: "
                          f"{len(got)} kept")
                except LoginWall:
                    # Dead session — every remaining group will also fail. Stop
                    # and surface it loudly rather than returning a false 0.
                    raise RuntimeError(
                        "Facebook session expired (hit the login wall). "
                        "Re-run: .venv/bin/python tools/fb_login_auto.py")
                except Exception as e:  # noqa: BLE001
                    print(f"  [fb_groups] failed on {url}: {e}")
                if i < len(groups) - 1:
                    page.wait_for_timeout(pause_ms)
        finally:
            context.close()
            browser.close()

    # Cross-group dedupe: the same offer is reposted to many groups with
    # different permalinks. Collapse by content fingerprint, keeping the first
    # (and remembering how many groups it appeared in).
    deduped, by_content = [], {}
    for l in results:
        ck = (l.raw or {}).get("content_key")
        if ck and ck in by_content:
            by_content[ck].raw["seen_in_groups"] = (
                by_content[ck].raw.get("seen_in_groups", 1) + 1)
            continue
        if ck:
            by_content[ck] = l
            l.raw["seen_in_groups"] = 1
        deduped.append(l)
    return deduped
