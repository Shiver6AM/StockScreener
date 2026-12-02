#!/usr/bin/env bash
# One-time setup of a fresh Oracle Cloud Ubuntu 24.04 (ARM) VM for StockScreener.
# Run as the default "ubuntu" user:  bash setup-server.sh
set -euo pipefail

echo "==> Updating packages"
sudo apt-get update -y
sudo apt-get upgrade -y
sudo apt-get install -y git curl ca-certificates

if ! command -v docker >/dev/null; then
  echo "==> Installing Docker (official convenience script)"
  curl -fsSL https://get.docker.com | sudo sh
  sudo usermod -aG docker "$USER"
fi

if ! command -v tailscale >/dev/null; then
  echo "==> Installing Tailscale"
  curl -fsSL https://tailscale.com/install.sh | sudo sh
fi

echo "==> Kernel setting recommended by Redis"
echo "vm.overcommit_memory = 1" | sudo tee /etc/sysctl.d/99-stockscreener.conf >/dev/null
sudo sysctl --system >/dev/null

echo "==> Enabling automatic security updates"
sudo apt-get install -y unattended-upgrades
sudo dpkg-reconfigure -f noninteractive unattended-upgrades

cat <<'EOF'

Done. Next steps (see infra/oracle/README.md):
  1. Log out and back in (so the docker group applies).
  2. sudo tailscale up        # sign in with the link it prints
  3. Clone the repo, create .env, run infra/oracle/deploy.sh
EOF
