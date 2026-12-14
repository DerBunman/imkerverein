#!/bin/sh
# Read-only checks. No creation, reset, migration, or deployment.
set -eu
: "${APP_IMAGE:?Missing approved application image reference}"
: "${POSTGRES_IMAGE:?Missing approved PostgreSQL image reference}"
: "${CADDY_IMAGE:?Missing approved Caddy image reference}"
: "${IMKERVEREIN_INSTANCE_ID:?Missing deployment identity}"
verify_image() {
    if ! printf '%s\n' "$2" | grep -Eq "^ghcr\\.io/derbunman/$1(:[^@ ]+)?@sha256:[0-9a-f]{64}$"; then
        echo "Refusing deployment: $1 image must be approved and digest-pinned." >&2
        exit 1
    fi
}
verify_image imkerverein "$APP_IMAGE"
verify_image imkerverein-postgres "$POSTGRES_IMAGE"
verify_image imkerverein-caddy "$CADDY_IMAGE"
for volume in imkerverein-prod-postgres imkerverein-prod-media-public imkerverein-prod-media-private imkerverein-prod-caddy-data imkerverein-prod-caddy-config; do
    actual="$(docker volume inspect --format '{{ index .Labels "imkerverein.instance" }}' "$volume")"
    if [ "$actual" != "$IMKERVEREIN_INSTANCE_ID" ]; then
        echo "Refusing deployment: unexpected volume identity for $volume." >&2
        exit 1
    fi
done
