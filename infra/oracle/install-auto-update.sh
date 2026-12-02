#!/usr/bin/env bash
# Turn on automatic updates: every 5 minutes the server checks GitHub, and when `main`
# has a new commit whose checks passed, it runs deploy.sh and posts the result to Discord.
#
#   bash infra/oracle/install-auto-update.sh            # turn on (run once, as the normal user)
#   bash infra/oracle/install-auto-update.sh --remove   # turn off
set -euo pipefail

repo_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
unit=stockscreener-update

if [[ "${1:-}" == "--remove" ]]; then
  sudo systemctl disable --now "$unit.timer" 2>/dev/null || true
  sudo rm -f "/etc/systemd/system/$unit.service" "/etc/systemd/system/$unit.timer"
  sudo systemctl daemon-reload
  echo "Automatic updates are off. Update by hand with: bash infra/oracle/deploy.sh"
  exit 0
fi

if [[ "$(id -u)" == "0" ]]; then
  echo "Run this as your normal user (e.g. ubuntu), not with sudo; it asks for sudo itself." >&2
  exit 1
fi
if ! id -nG | tr ' ' '\n' | grep -qx docker; then
  echo "Your user isn't in the docker group yet. Log out and back in, then run this again." >&2
  exit 1
fi
command -v python3 >/dev/null || sudo apt-get install -y python3

sudo tee "/etc/systemd/system/$unit.service" >/dev/null <<UNIT
[Unit]
Description=StockScreener: deploy new commits on main
After=network-online.target docker.service
Wants=network-online.target

[Service]
Type=oneshot
User=$USER
WorkingDirectory=$repo_dir
Environment=HOME=$HOME
ExecStart=/usr/bin/env bash $repo_dir/infra/oracle/auto-update.sh
TimeoutStartSec=1h
Nice=10
UNIT

sudo tee "/etc/systemd/system/$unit.timer" >/dev/null <<UNIT
[Unit]
Description=StockScreener: check GitHub for updates every 5 minutes

[Timer]
OnBootSec=3min
OnUnitActiveSec=5min
RandomizedDelaySec=30s
Persistent=true

[Install]
WantedBy=timers.target
UNIT

sudo systemctl daemon-reload
sudo systemctl enable --now "$unit.timer"

cat <<MSG

Automatic updates are on. The server checks GitHub every 5 minutes.
  See what it did:   journalctl -u $unit -n 50
  Next check:        systemctl list-timers $unit.timer
  Check right now:   sudo systemctl start $unit
  Turn off:          bash infra/oracle/install-auto-update.sh --remove
Results go to the Discord webhook in .env (DISCORD_ADMIN_WEBHOOK_URL), if set.
MSG
