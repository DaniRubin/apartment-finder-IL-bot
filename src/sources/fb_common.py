"""Shared Playwright helpers + geo-matching for the Facebook sources.

IMPORTANT / HONEST CAVEAT
-------------------------
Facebook's Terms of Service prohibit automated scraping. These modules drive a
logged-in browser session using YOUR account via a persistent Chrome profile
directory (fb_profile/, created the first time you run tools/fb_login_auto.py).
This carries real risks:

  * Facebook may rate-limit, checkpoint, or flag/ban the account.
  * The page markup changes often, so parsing WILL break periodically.

Mitigations baked in: we reuse one PERSISTENT browser profile (same approach as
Madlan) so the logged-in session survives across runs for weeks/months instead
of expiring every few days like the old single-snapshot fb_state.json did. We
run with a realistic UA, scroll gently, and cap how much we read. Treat these
sources as best-effort. If they cause account trouble, disable them in
config.yaml (facebook_marketplace / facebook_groups -> false).

GEO MATCHING
------------
FB posts carry no coordinates, so the [lat,lng] polygon can't be applied to
them. Instead we match on text: a post is kept if it names one of the target
NEIGHBORHOODS (by any alias) or any STREET inside those neighborhoods. The
street/neighborhood catalog lives under `facebook_areas` in config.yaml and is
generated from OpenStreetMap by tools/regen_streets.py — edit freely.

Because the target areas span more than one municipality (נחלת יצחק is
officially Tel Aviv, הבורסה straddles the RG/TA edge), the "names another city"
reject is applied ONLY as a tie-breaker: if a post already names a target
area/street it is in-area and never rejected on city grounds.
"""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
PROFILE_DIR = ROOT / "fb_profile"
# Legacy single-snapshot session file. Kept only so has_session() still reports
# "logged in" for an older install that hasn't migrated to the profile yet.
STATE_PATH = ROOT / "fb_state.json"

UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0 Safari/537.36"
)


def has_session():
    """True if a persistent FB profile (or legacy state file) exists.

    A profile existing doesn't guarantee the cookies are still valid — FB can
    still log us out — but it means login was done at least once. The sources
    detect an expired session at runtime (the login-wall check) and tell you to
    re-run tools/fb_login_auto.py.
    """
    return PROFILE_DIR.exists() or STATE_PATH.exists()


def new_context(playwright, headless=True):
    """Launch a persistent Chrome profile carrying the logged-in FB session.

    Returns (context, context) — the same object twice — so existing callers
    that do `browser, context = new_context(p)` and later `context.close();
    browser.close()` keep working: closing a persistent context closes the
    browser, and a second close() is a harmless no-op.

    Uses real Chrome (channel="chrome") with a persistent user-data dir, the
    same resilient pattern Madlan uses to hold a bot-wall cookie across runs.
    """
    if not has_session():
        raise RuntimeError(
            "No Facebook session found. Run "
            "`.venv/bin/python tools/fb_login_auto.py` once to log in."
        )
    PROFILE_DIR.mkdir(exist_ok=True)
    context = playwright.chromium.launch_persistent_context(
        str(PROFILE_DIR),
        headless=headless,
        channel="chrome",
        user_agent=UA,
        locale="he-IL",
        viewport={"width": 1280, "height": 2000},
        # Park the window off-screen so the scheduled scan doesn't flash a
        # visible browser or steal focus (matches Madlan).
        args=["--window-position=-2400,-2400", "--window-size=1280,2000"],
    )
    return context, context


# ── Price / rooms parsing ──────────────────────────────────────────────────

# Numbers that are clearly NOT rent: floor, size, phone, year. We strip these
# tokens before scanning for a price so "קומה 3" / '90 מ"ר' don't masquerade
# as the rent and push a good post out of the price window.
_NOT_PRICE_RE = re.compile(
    r"(?:קומה|קומת)\s*\d+"
    r"|\d+\s*(?:מ\"?ר|מטר|מ׳|sqm)"
    r"|\d+\s*(?:חדר|חד|rooms?)"
    r"|0\d[-\s]?\d{3}[-\s]?\d{4}"  # Israeli phone
)

# A rent-labelled amount: a number next to a rent word (שכ"ד / שכירות / דמי
# שכירות / "מחיר") OR the ₪ / ש"ח / שקל symbols, on either side. This is the
# strongest signal — a number glued to שכ"ד is the rent, not the arnona.
_PRICE_LABELLED_RE = re.compile(
    r'(?:שכ["׳\']?ד|שכירות|דמי\s*שכירות|שכ"ד\s*חודשי|מחיר)\s*:?\s*([\d,]{3,7})'
)
# A shekel-anchored amount: a number sitting next to ₪ / ש"ח / "שקל" on either
# side. Reliable, but weaker than a rent label (ארנונה/ועד are also "ש"ח").
_PRICE_ANCHORED_RE = re.compile(
    r"(?:₪|ש\"?ח|שקל\w*)\s*([\d,]{3,7})"
    r"|([\d,]{3,7})\s*(?:₪|ש\"?ח|שקל\w*)"
)
# Fallback: any plausible monthly-rent magnitude as a bare number, used only
# when nothing is labelled/anchored. A trailing/leading comma is fine (thousands
# separators and list commas), so we do NOT forbid an adjacent comma.
_PRICE_BARE_RE = re.compile(r"(?<!\d)([1-9]\d{3,4}|[1-5]\d{4})(?!\d)")


def _to_float(s):
    try:
        return float(s.replace(",", ""))
    except (ValueError, AttributeError):
        return None


def parse_price(text):
    """Pull a monthly shekel rent out of free text.

    Priority: (1) a rent-labelled amount (שכ"ד 4000) — strongest; (2) a
    shekel-anchored amount (₪5,500 / 5500 ש"ח); (3) a bare number in a sane
    rent range. Floor/size/phone tokens are masked first so they can't be
    mistaken for the price.
    """
    if not text:
        return None
    masked = _NOT_PRICE_RE.sub(" ", text)
    for m in _PRICE_LABELLED_RE.finditer(masked):
        val = _to_float(m.group(1))
        if val and 1000 <= val <= 100000:
            return val
    for m in _PRICE_ANCHORED_RE.finditer(masked):
        val = _to_float(m.group(1) or m.group(2))
        if val and 1500 <= val <= 100000:  # >=1500 skips arnona/ועד (~300)
            return val
    for m in _PRICE_BARE_RE.finditer(masked):
        val = _to_float(m.group(1))
        if val and 2000 <= val <= 60000:
            return val
    return None


def parse_rooms(text):
    """Pull room count out of Hebrew/English free text."""
    if not text:
        return None
    m = re.search(r"(\d(?:\.\d)?)\s*(?:חדרים|חדר|rooms?|חד['׳]?)", text)
    if m:
        return _to_float(m.group(1))
    return None


# ── Hebrew-aware name matching ──────────────────────────────────────────────

def _norm(s):
    """Normalize for matching: drop geresh/gershayim/quotes, collapse spaces.

    Keeps word spacing (so we can match whole words) but removes the Hebrew
    geresh (׳), gershayim (״) and ASCII quotes so תרע"ד / תרע״ד / תרעד all
    collapse to תרעד.
    """
    s = re.sub(r"[׳״'\"]", "", s or "")
    return re.sub(r"\s+", " ", s).strip()


_LETTER = r"[0-9A-Za-z֐-׿]"
# Hebrew one-letter prepositions/article that attach as a prefix to a name:
# ב(in) ל(to) ה(the) מ(from) ו(and) ש(that) כ(as). We allow exactly ONE of
# these (optionally with a maqaf/hyphen) immediately before the name, so
# 'בתרעד' matches but an arbitrary longer word does not.
_PREFIX = r"(?:[בלהמושכ]-?)?"
_NONLETTER = r"(?:^|[^0-9A-Za-z֐-׿])"

# Cities OTHER than the target areas. Used only as a tie-breaker (see module
# docstring): a post naming one of these is rejected ONLY if it does not also
# name a target area/street. תל אביב / נחלת יצחק are deliberately NOT here —
# נחלת יצחק IS a target and sits inside Tel Aviv.
_OTHER_CITIES = [
    "בת ים", "חולון", "הרצליה", "פתח תקווה", "פתח תקוה", "בני ברק",
    "ראשון לציון", "חיפה", "ירושלים", "נתניה", "כפר סבא", "רעננה",
    "באר שבע", "אשדוד", "אשקלון", "רמת השרון", "הוד השרון", "יהוד",
    "קריית אונו", "קרית אונו", "אור יהודה", "גבעת שמואל",
]


def _names_any(text, names):
    """True if `text` names any of `names` as a word (Hebrew prefix allowed)."""
    hay = _norm(text)
    for name in names:
        if not name or not name.strip():
            continue
        pat = re.escape(_norm(name))
        if re.search(rf"{_NONLETTER}{_PREFIX}{pat}(?!{_LETTER})", hay):
            return True
    return False


def names_other_city(text):
    """True if the post clearly names a city other than the target areas."""
    return _names_any(text, _OTHER_CITIES)


def _flatten_areas(cfg):
    """Return (all_place_names, all_street_names) from config.

    Supports the new `facebook_areas` structure AND the legacy flat
    `facebook_streets` / `facebook_neighborhoods` lists, so an old config keeps
    working.
    """
    places, streets = [], []
    areas = cfg.get("facebook_areas") or {}
    for _hood, spec in areas.items():
        spec = spec or {}
        places.extend(spec.get("aliases") or [])
        streets.extend(spec.get("streets") or [])
    # legacy fallthrough
    places.extend(cfg.get("facebook_neighborhoods") or [])
    streets.extend(cfg.get("facebook_streets") or [])
    return places, streets


def match_area(text, cfg):
    """Best-effort geo gate for a coordinate-less FB post.

    Returns the matched neighborhood name (str) if the post names a target
    neighborhood or a street inside one, "" if it does not match any target,
    or None if filtering is disabled (treat as pass-through, unknown area).

    The cross-city reject only fires when the post does NOT name a target
    area/street, so multi-city areas like נחלת יצחק (Tel Aviv) survive.
    """
    if not cfg.get("facebook_street_filter", True):
        return None  # filtering off -> pass, area unknown
    areas = cfg.get("facebook_areas") or {}
    for hood, spec in areas.items():
        spec = spec or {}
        if _names_any(text, spec.get("aliases") or [hood]):
            return hood
        if _names_any(text, spec.get("streets") or []):
            return hood
    # legacy flat lists -> generic match, no specific hood name
    legacy_places = cfg.get("facebook_neighborhoods") or []
    legacy_streets = cfg.get("facebook_streets") or []
    if _names_any(text, legacy_places) or _names_any(text, legacy_streets):
        return "in-area"
    if not areas and not legacy_places and not legacy_streets:
        return None  # nothing configured -> don't filter
    return ""  # configured, but no target named -> reject


def in_target_area(text, cfg):
    """Boolean geo gate. Keep post iff it matches a target area (or filter off).

    A post that names another city is kept ONLY if it still names a target
    area/street (tie-breaker handled by match_area); otherwise a cross-city
    mention is an extra reason to drop it.
    """
    m = match_area(text, cfg)
    if m is None:
        return True  # filtering disabled
    if m:
        return True  # matched a target area/street (wins over any city name)
    return False  # configured filter, nothing in-area named


# ── Agency (תיווך) detection + content fingerprint ──────────────────────────

# A post/listing is "via agency" if it says so. "ללא תיווך" / "ללא דמי תיווך"
# means the opposite, so we check for a negation right around the word first.
_NO_AGENCY_RE = re.compile(r"ללא\s+(?:דמי\s+)?תיווך|ללא\s+עמלת\s+תיווך|no\s+fee")
_AGENCY_RE = re.compile(r"תיווך|מתיווך|בתיווך|דמי\s*תיווך|מתווך|realtor|agency")


def from_agency(text):
    """True if the free text indicates the listing is via a real-estate agent.

    'ללא תיווך' (no agent) returns False even though it contains 'תיווך'.
    """
    if not text:
        return False
    if _NO_AGENCY_RE.search(text):
        return False
    return bool(_AGENCY_RE.search(text))


def content_key(text):
    """A stable fingerprint of a post's body for cross-group dedupe.

    The SAME offer is cross-posted to many groups with different permalinks, so
    we can't dedupe on URL. We normalize the text (strip punctuation/bidi/
    digits-runs collapse) and hash the first chunk of meaningful words.
    """
    import hashlib
    t = _norm(text).lower()
    t = re.sub(r"[^0-9a-z֐-׿ ]+", " ", t)
    t = re.sub(r"\s+", " ", t).strip()
    # first ~180 chars of normalized body is plenty to identify a reposted ad
    return hashlib.sha1(t[:180].encode("utf-8")).hexdigest()[:16]


# ── Backwards-compatible shims (older source modules import these) ───────────

def street_in_polygon(text, streets):
    """Legacy entry point: True if text names any street in `streets`."""
    if not streets:
        return True
    return _names_any(text, streets)
