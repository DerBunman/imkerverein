"""Fail closed on changes to the narrow reviewed configuration of the Caddy JWK risk.

This is a regression guard, not a call-graph/reachability proof. Other relevant
application/SQL/permission changes require review under AGENTS.md.
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CADDYFILE = """{
    admin off
    log {
        format filter {
            fields {
                request>uri regexp "\\?.*$" "?[redacted]"
                request>uri regexp "(/konto/einladung/link/)[^/?#]+" "${1}[redacted]"
                request>uri regexp "(/konto/email-aendern/link/)[^/?#]+" "${1}[redacted]"
                request>uri regexp "(/konto/passwort-zuruecksetzen/)[^/?#]+/[^/?#]+" "${1}[redacted]"
                request>uri regexp "(/mitglied-werden/link/)[^/?#]+" "${1}[redacted]"
                request>uri regexp "(/termine/abo/)[^/?#]+" "${1}[redacted]"
                request>headers>Referer regexp "\\?.*$" "?[redacted]"
                request>headers>Referer regexp "(/konto/einladung/link/)[^/?#]+" "${1}[redacted]"
                request>headers>Referer regexp "(/konto/email-aendern/link/)[^/?#]+" "${1}[redacted]"
                request>headers>Referer regexp "(/konto/passwort-zuruecksetzen/)[^/?#]+/[^/?#]+" "${1}[redacted]"
                request>headers>Referer regexp "(/mitglied-werden/link/)[^/?#]+" "${1}[redacted]"
                request>headers>Referer regexp "(/termine/abo/)[^/?#]+" "${1}[redacted]"
            }
            wrap json
        }
    }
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
