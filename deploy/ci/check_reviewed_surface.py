"""Fail closed on changes to the narrow reviewed configuration of the Caddy JWK risk.

This is a regression guard, not a call-graph/reachability proof. Other relevant
application/SQL/permission changes require review under AGENTS.md.
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CADDYFILE = """{
    admin off
}

{$DOMAIN} {
    request_body {
        max_size 5MB
    }
    encode zstd gzip
    reverse_proxy app:8000
}
"""


def main():
    actual = (ROOT / "deploy/caddy/Caddyfile").read_text()
    if actual.strip() != CADDYFILE.strip():
        raise SystemExit("Caddy configuration changed: re-review JWK/ACME risk and guard")
    print("Reviewed fixed-domain reverse proxy configuration verified")


if __name__ == "__main__":
    main()
