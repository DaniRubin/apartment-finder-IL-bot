"""Orchestrator: poll enabled sources, dedupe, email new listings.

Run (all enabled):   python -m src.main            # all enabled sources
Run (one source):    python -m src.main --only yad2 # restrict to Yad2
Prime (no email):    python -m src.main --prime

Design notes:
  * Each source is isolated — if one throws (very likely for the FB ones),
    we log it and keep going so a Facebook break never kills Yad2 alerts.
  * We only mark listings 'seen' AFTER a successful email, so a send failure
    doesn't silently swallow listings you never got told about.
  * Madlan + Facebook drive a browser that needs a real logged-in GUI session.
    The launchd agent runs inside your logged-in Mac session, so it can drive
    that browser — keep the Mac awake and logged in at scan time. Use --only
    to restrict to a single source (e.g. Yad2-only) if you prefer.
"""

import sys
from pathlib import Path

import yaml
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src import dedupe, emailer, scoring              # noqa: E402
from src.sources import fb_groups, fb_marketplace, madlan, yad2  # noqa: E402
from tools import setup_wizard                         # noqa: E402

SOURCE_FNS = {
    "yad2": yad2.fetch,
    "madlan": madlan.fetch,
    "facebook_marketplace": fb_marketplace.fetch,
    "facebook_groups": fb_groups.fetch,
}


def load_config():
    with open(ROOT / "config.yaml", encoding="utf-8") as f:
        return yaml.safe_load(f)


def collect(cfg, only=None):
    """Run every enabled source, isolating failures.

    only: optional set/list of source names to restrict to (others skipped even
    if enabled in config). Used by the scheduled job to run Yad2 alone.
    """
    found = []
    for name, enabled in (cfg.get("sources") or {}).items():
        if not enabled:
            continue
        if only and name not in only:
            continue
        fn = SOURCE_FNS.get(name)
        if not fn:
            print(f"[warn] unknown source '{name}' in config, skipping")
            continue
        try:
            items = fn(cfg)
            print(f"[{name}] {len(items)} matching listing(s)")
            found.extend(items)
        except Exception as e:
            print(f"[{name}] ERROR: {e}")
    return found


def main(prime=False, only=None):
    """Scan sources and email new listings.

    prime=True: record everything currently listed as 'seen' WITHOUT emailing.
    Run this once before the first scheduled scan so you don't get flooded with
    a digest of every apartment already on the market — only genuinely new ones
    thereafter.

    only: restrict to these source names (e.g. {"yad2"} for the launchd job).
    """
    # First-run gate: make the bot personal to this user before it ever scans.
    if not setup_wizard.is_configured():
        if sys.stdin.isatty():
            # Interactive terminal: walk them through email + areas, then prime
            # so the very first scheduled email isn't a flood of existing ads.
            rc = setup_wizard.run()
            if rc != 0 or not setup_wizard.is_configured():
                return rc or 1
            print("\nPriming: recording today's listings as 'seen' (no email)…")
            prime = True
        else:
            # Non-interactive (e.g. the launchd job) can't prompt — refuse to
            # run rather than scan with placeholder settings / no credentials.
            print("[setup] Not configured yet. Run interactively once:\n"
                  "        .venv/bin/python -m src.main\n"
                  "  (it will ask for your email + areas, then prime).")
            return 1

    load_dotenv(ROOT / ".env")
    cfg = load_config()

    found = collect(cfg, only=only)
    new = dedupe.filter_new(found)
    print(f"[dedupe] {len(new)} new of {len(found)} total")

    if prime:
        dedupe.mark_seen(found)
        print(f"[prime] marked {len(found)} current listing(s) as seen; no email")
        return 0

    if not new:
        print("Nothing new. Done.")
        return 0

    # Score each new listing 0..100 and present best-first in the email.
    for l in new:
        scoring.score(l, cfg["price_min"], cfg["price_max"])
    new.sort(key=lambda l: (l.score is not None, l.score or 0), reverse=True)

    recipients = emailer._recipients(cfg["email_to"])
    emailer.send(new, cfg["email_to"])
    dedupe.mark_seen(new)
    print(f"[email] sent {len(new)} listing(s) to {', '.join(recipients)}")
    return 0


def _parse_only(argv):
    """`--only yad2,madlan` or `--only yad2` -> {"yad2","madlan"} (None if absent)."""
    if "--only" not in argv:
        return None
    i = argv.index("--only")
    if i + 1 >= len(argv):
        return None
    return {s.strip() for s in argv[i + 1].split(",") if s.strip()}


if __name__ == "__main__":
    raise SystemExit(main(
        prime="--prime" in sys.argv,
        only=_parse_only(sys.argv),
    ))
