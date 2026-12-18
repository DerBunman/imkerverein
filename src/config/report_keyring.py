"""Strict, dependency-free parser for the membership-report HMAC key ring."""

import re
import sys

_KEY_ID = re.compile(r"[a-z0-9][a-z0-9_-]{0,15}\Z", re.ASCII)
_KEY_HEX = re.compile(r"[0-9a-f]{64}\Z", re.ASCII)


def parse_report_hmac_keys(value, *, required=True):
    """Parse exact ``id:hex`` entries without trimming or normalizing input."""
    if value is None or value == "":
        if required:
            raise ValueError("A non-empty report integrity key ring is required.")
        return []

    keys = []
    seen_ids = set()
    for entry in value.split(","):
        if not entry or entry.count(":") != 1:
            raise ValueError("Invalid report integrity key ring format.")
        key_id, key_hex = entry.split(":", 1)
        if not _KEY_ID.fullmatch(key_id) or not _KEY_HEX.fullmatch(key_hex) or key_id in seen_ids:
            raise ValueError("Invalid report integrity key ring format.")
        seen_ids.add(key_id)
        keys.append((key_id, bytes.fromhex(key_hex)))
    return keys


def main():
    """Validate a key ring read from stdin; never echo key material."""
    try:
        parse_report_hmac_keys(sys.stdin.read())
    except ValueError:
        print("Invalid DJANGO_MEMBERSHIP_REPORT_HMAC_KEYS.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
