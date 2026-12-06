#!/usr/bin/env bash
# One-shot setup: venv, deps, playwright browser, and the hourly launchd job.
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$PROJECT_DIR"

echo "==> Creating virtualenv (.venv)"
python3 -m venv .venv
VENV_PY="$PROJECT_DIR/.venv/bin/python"

echo "==> Installing Python deps"
"$VENV_PY" -m pip install --quiet --upgrade pip
"$VENV_PY" -m pip install --quiet -r requirements.txt

echo "==> Installing Playwright Chromium (for the Facebook sources — optional)"
# Non-fatal: Yad2 + email don't need a browser. On a TLS-intercepting network
# this download can fail; that must NOT block the rest of setup.
if "$VENV_PY" -m playwright install chromium; then
  echo "    Chromium installed."
else
  echo "    WARNING: Chromium download failed (likely a TLS proxy on this network)."
  echo "    Yad2 + email will still work. To enable Facebook later, run from a"
  echo "    normal network, or set NODE_EXTRA_CA_CERTS=/path/to/proxy-ca.pem and"
  echo "    re-run:  .venv/bin/python -m playwright install chromium"
fi

echo "==> Checking .env"
if [ ! -f .env ]; then
  cp .env.example .env
  echo "    Created .env from template — EDIT IT with your Gmail + app password."
fi

echo "==> Rendering launchd job"
PLIST_DST="$HOME/Library/LaunchAgents/com.apartmentfinder.plist"
sed -e "s#__VENV_PYTHON__#$VENV_PY#g" \
    -e "s#__PROJECT_DIR__#$PROJECT_DIR#g" \
    -e "s#__HOME__#$HOME#g" \
    com.apartmentfinder.plist > "$PLIST_DST"

echo "==> Loading the scan job (runs 08:00, 14:00, 20:00 daily)"
launchctl unload "$PLIST_DST" 2>/dev/null || true
launchctl load "$PLIST_DST"

echo ""
echo "Done. Next steps:"
echo "  1. Edit .env with your Gmail address + app password."
echo "  2. Edit config.yaml with your rooms/price/polygon + email_to."
echo "  3. Test once:   .venv/bin/python -m src.main"
echo "  4. (optional) For Facebook: .venv/bin/python tools/fb_login_auto.py"
echo "     (groups are on by default; marketplace is off)."
echo "  5. Prime, so your first scheduled email isn't a flood of existing ads:"
echo "         .venv/bin/python -m src.main --prime"
echo ""
echo "The job runs 3x/day (08/14/20). Mac must be awake & logged in; a missed"
echo "slot runs on next wake. Logs: $HOME/Library/Logs/apartmentfinder.log"
echo "To stop it:  launchctl unload $PLIST_DST"
