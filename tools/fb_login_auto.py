"""Headful Facebook login into the PERSISTENT profile (no Enter needed).

Opens a real Chrome window on the project's persistent FB profile
(fb_profile/), waits for YOU to log in (including 2FA / checkpoint), and polls
for the `c_user` cookie — the id cookie Facebook sets only once you're actually
logged in. Because the profile is persistent, Chrome writes the cookies to
fb_profile/ itself; there is no separate state file to save. The session then
survives across scan runs for weeks/months (same approach as Madlan), so you
should rarely need to run this again.

Run:  .venv/bin/python tools/fb_login_auto.py
"""

import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
PROFILE_DIR = ROOT / "fb_profile"
UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0 Safari/537.36"
)
TIMEOUT_S = 600
POLL_S = 3


def c_user(context):
    """Return the Facebook `c_user` cookie value if present, else None."""
    for ck in context.cookies():
        if ck.get("name") == "c_user" and ck.get("value"):
            return ck["value"]
    return None


def main():
    PROFILE_DIR.mkdir(exist_ok=True)
    with sync_playwright() as p:
        # Real Chrome, headful, ON-SCREEN so you can actually log in. Persistent
        # context => cookies are written into fb_profile/ automatically.
        context = p.chromium.launch_persistent_context(
            str(PROFILE_DIR),
            headless=False,
            channel="chrome",
            user_agent=UA,
            locale="he-IL",
            viewport={"width": 1280, "height": 900},
        )
        page = context.pages[0] if context.pages else context.new_page()

        # Already logged in from a prior run? Then there's nothing to do.
        page.goto("https://www.facebook.com/", wait_until="domcontentloaded")
        if c_user(context):
            uid = c_user(context)
            print(f"✓ Already logged in as user {uid} (profile: {PROFILE_DIR}).",
                  flush=True)
            context.close()
            return 0

        page.goto("https://www.facebook.com/login",
                  wait_until="domcontentloaded")
        print("\nA Chrome window opened (bring it to front).")
        print("1) Log into Facebook fully (complete any 2FA / checkpoint).")
        print("2) When your feed loads this auto-detects it — don't touch the")
        print("   terminal.\n", flush=True)

        deadline = time.time() + TIMEOUT_S
        saved = False
        while time.time() < deadline:
            uid = c_user(context)
            if uid:
                time.sleep(2)  # let post-login cookies settle
                if c_user(context):
                    print(f"✓ Logged in as user {uid}. Session persisted to "
                          f"{PROFILE_DIR}", flush=True)
                    saved = True
                    break
            print(f"  waiting for login... ({int(deadline - time.time())}s)",
                  flush=True)
            time.sleep(POLL_S)

        context.close()
        if not saved:
            print("✗ Did not detect a logged-in session (no c_user cookie).",
                  file=sys.stderr)
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
