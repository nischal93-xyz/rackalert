#!/usr/bin/env python3
"""Generate a local ``.env`` with fresh secrets for development.

Usage:  python scripts/bootstrap_dev.py [--force] [--out .env]

Creates random values for every secret RackAlert needs (TOTP data key, VAPID key pair,
webhook signing secret, database / MQTT passwords). Nothing is ever hard-coded in the
repository; ``.env`` is git-ignored. Existing files are never overwritten without --force.
"""

from __future__ import annotations

import argparse
import base64
import secrets
import sys
from pathlib import Path


def fernet_key() -> str:
    return base64.urlsafe_b64encode(secrets.token_bytes(32)).decode()


def vapid_pair() -> tuple[str, str]:
    """Return (private_key_b64url, public_key_b64url) for Web Push (P-256)."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec

    key = ec.generate_private_key(ec.SECP256R1())
    priv = key.private_numbers().private_value.to_bytes(32, "big")
    pub = key.public_key().public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
    )
    b64 = lambda b: base64.urlsafe_b64encode(b).rstrip(b"=").decode()  # noqa: E731
    return b64(priv), b64(pub)


def render(template: str) -> str:
    vapid_priv, vapid_pub = vapid_pair()
    values = {
        "RACKALERT_DATA_KEY": fernet_key(),
        "RACKALERT_VAPID_PRIVATE_KEY": vapid_priv,
        "RACKALERT_VAPID_PUBLIC_KEY": vapid_pub,
        "NEXT_PUBLIC_VAPID_PUBLIC_KEY": vapid_pub,
        "RACKALERT_WEBHOOK_SECRET": secrets.token_urlsafe(32),
        "POSTGRES_PASSWORD": secrets.token_urlsafe(24),
        "RACKALERT_MQTT_PASSWORD": secrets.token_urlsafe(24),
        "SIMULATOR_MQTT_PASSWORD": secrets.token_urlsafe(24),
        "RACKALERT_SIMULATOR_TOKEN": secrets.token_urlsafe(24),
    }
    out = []
    for line in template.splitlines():
        key = line.split("=", 1)[0].strip() if "=" in line and not line.startswith("#") else None
        if key in values:
            out.append(f"{key}={values[key]}")
        else:
            out.append(line)
    text = "\n".join(out) + "\n"
    # keep the derived values consistent
    pg = values["POSTGRES_PASSWORD"]
    return text.replace("${POSTGRES_PASSWORD}", pg)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", default=".env")
    ap.add_argument("--template", default=".env.example")
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args(argv)
    root = Path(__file__).resolve().parent.parent
    out = (root / args.out) if not Path(args.out).is_absolute() else Path(args.out)
    if out.exists() and not args.force:
        print(f"{out} exists; use --force to regenerate (this rotates every secret)")
        return 1
    template = (root / args.template).read_text()
    out.write_text(render(template), encoding="utf-8", newline="\n")
    out.chmod(0o600)
    print(f"wrote {out} with fresh secrets")
    return 0


if __name__ == "__main__":
    sys.exit(main())
