#!/usr/bin/env bash
# Full manual scan — Yad2 + Madlan + Facebook — and email new listings.
#
# Run this from YOUR terminal (Terminal.app / iTerm) when you want the browser
# sources. Madlan (Cloudflare+PerimeterX) and Facebook need a real logged-in
# GUI session to pass their bot walls, which the scheduled launchd agent does
# NOT have — so launchd runs Yad2 only, and this script covers the rest.
#
# Tip: if Facebook reports "session expired", refresh it once with:
#     .venv/bin/python tools/fb_login_auto.py
set -euo pipefail
cd "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
exec .venv/bin/python -m src.main "$@"
