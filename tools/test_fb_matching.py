#!/usr/bin/env python3
"""Smoke tests for the Facebook geo/price matching.

Run:  .venv/bin/python tools/test_fb_matching.py
No network or browser needed — pure logic over config.yaml.
"""

import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.sources import fb_common as fc  # noqa: E402

CFG = yaml.safe_load(open(ROOT / "config.yaml", encoding="utf-8"))

AREA_CASES = [
    ("דירה 3 חדרים להשכרה בשכונת הראשונים רמת גן, ₪6,500", True,
     "neighborhood alias"),
    ("להשכרה דירת 3 חד' ברחוב תרע\"ד, 5800 ש\"ח", True,
     "street with gershayim + Hebrew prefix"),
    ("דירה להשכרה בנחלת יצחק תל אביב, 7000 שקל", True,
     "Nachalat Yitzhak IS Tel Aviv — must NOT be rejected as other-city"),
    ("להשכרה בבורסה רמת גן ליד אבא הלל, 8000 ₪", True, "bursa alias"),
    ("דירת גן ברחוב ערבי נחל, קומה 2, 90 מ\"ר, 7200 ש\"ח", True,
     "target street + floor/size noise"),
    ("דירה יפה להשכרה בבת ים 4500 ש\"ח", False,
     "other city, no target named -> reject"),
    ("דירה להשכרה בחולון ברחוב סוקולוב", False, "other-city street, not ours"),
]

PRICE_CASES = [
    ("₪6,500 בחודש", 6500),
    ("5800 ש\"ח", 5800),
    ("קומה 3, 90 מ\"ר, 7200 ש\"ח", 7200),
    ("דירת 3 חדרים, 0523334444, מחיר 6000 ₪", 6000),
    ("4 חדרים בלי מחיר", None),
]


def main():
    ok = True
    for text, want, note in AREA_CASES:
        hood = fc.match_area(text, CFG)
        passed = bool(hood) == want
        ok &= passed
        print(f"{'PASS' if passed else 'FAIL'} [{hood!r:14}] {note}")
    print()
    for text, want in PRICE_CASES:
        got = fc.parse_price(text)
        passed = got == want
        ok &= passed
        print(f"{'PASS' if passed else 'FAIL'} parse_price({text!r}) -> {got}")
    print("\nALL PASS" if ok else "\nSOME FAILED")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
