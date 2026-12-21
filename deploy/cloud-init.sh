#!/bin/bash
# RackAlert one-paste server setup (cloud-init "user data").
#
# Paste this whole file into the "Initialization script" / "User data" box when you
# create an Ubuntu 22.04/24.04 VM (Oracle Cloud Always Free, or any other cloud).
# It installs Docker, downloads RackAlert, generates fresh secrets, gets a real
# HTTPS certificate for https://<public-ip>.sslip.io and starts everything.
# First boot takes about 10-15 minutes. Progress log: /var/log/rackalert-setup.log
#
# >>> Change this line before pasting: friends need this code to create an account.
INVITE_CODE="change-me-to-something-only-your-friends-know"
#
# Optional: use your own domain instead of <ip>.sslip.io (point its DNS A record here).
DOMAIN=""
REPO="https://github.com/nischal93-xyz/rackalert.git"
DIR="/opt/rackalert"

set -euo pipefail
exec > >(tee -a /var/log/rackalert-setup.log) 2>&1
echo "== RackAlert setup started $(date -u)"

export DEBIAN_FRONTEND=noninteractive
apt-get update -y
apt-get install -y ca-certificates curl git python3 python3-cryptography

# Small VMs (1 GB RAM) need swap to build the web app.
if [ ! -f /swapfile ]; then
  fallocate -l 4G /swapfile && chmod 600 /swapfile && mkswap /swapfile && swapon /swapfile
  echo "/swapfile none swap sw 0 0" >> /etc/fstab
fi

# Oracle's Ubuntu images block inbound ports in iptables; open 80 and 443.
if iptables -S INPUT 2>/dev/null | grep -q "REJECT"; then
  iptables -I INPUT 1 -p tcp --dport 80 -m state --state NEW -j ACCEPT
  iptables -I INPUT 1 -p tcp --dport 443 -m state --state NEW -j ACCEPT
  command -v netfilter-persistent >/dev/null && netfilter-persistent save || true
fi

if ! command -v docker >/dev/null; then
  curl -fsSL https://get.docker.com | sh
fi
systemctl enable --now docker

if [ ! -d "$DIR/.git" ]; then
  git clone --depth 1 "$REPO" "$DIR"
fi
cd "$DIR"

if [ ! -f .env ]; then
  python3 scripts/bootstrap_dev.py
  if [ -z "$DOMAIN" ]; then
    IP="$(curl -fsS https://api.ipify.org || curl -fsS https://ifconfig.me)"
    DOMAIN="${IP}.sslip.io"
  fi
  {
    echo "RACKALERT_DOMAIN=${DOMAIN}"
    echo "RACKALERT_SIGNUP_CODE=${INVITE_CODE}"
    echo "RACKALERT_TRUSTED_PROXY_HOPS=1"
    echo "RACKALERT_WEB_BIND=127.0.0.1"
  } >> .env
fi

docker compose --profile public up -d --build

DOMAIN="$(grep '^RACKALERT_DOMAIN=' .env | cut -d= -f2)"
echo "RackAlert is running at https://${DOMAIN}" | tee /etc/motd
echo "== RackAlert setup finished $(date -u): https://${DOMAIN}"
