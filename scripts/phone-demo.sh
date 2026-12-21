#!/usr/bin/env bash
# Start RackAlert and print a free public HTTPS link you can open on your phone.
# Requires Docker (Desktop) and Python 3. No accounts needed.
set -euo pipefail
cd "$(dirname "$0")/.."

if [ ! -f .env ]; then
  python3 -m pip install --quiet --user cryptography 2>/dev/null || true
  python3 scripts/bootstrap_dev.py
fi

echo "Building and starting RackAlert (first run takes a few minutes)..."
docker compose --profile tunnel up -d --build

echo "Waiting for the public HTTPS link..."
url=""
for _ in $(seq 1 90); do
  url=$(docker compose --profile tunnel logs tunnel 2>/dev/null | grep -oE 'https://[a-z0-9-]+\.trycloudflare\.com' | tail -1 || true)
  [ -n "$url" ] && break
  sleep 2
done
if [ -z "$url" ]; then
  echo "No tunnel URL yet. Check: docker compose --profile tunnel logs tunnel" >&2
  exit 1
fi

cat <<MSG

  RackAlert is live:  $url

  On your phone:
    1. Open the link (Android: Chrome; iPhone: Safari).
    2. Create an account and set up 2FA with an authenticator app.
    3. iPhone only: Share -> Add to Home Screen, then open RackAlert from the home screen.
    4. On-call -> Enable phone push -> Send test alert.
    5. Overview -> Simulator fault injection -> inject a leak to get a Critical alarm.

  The link changes every time the tunnel restarts. Stop everything with:
    docker compose --profile tunnel down
MSG
