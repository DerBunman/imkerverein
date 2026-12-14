#!/bin/sh
# Read-only checks. No creation, reset, migration, or deployment.
set -eu
: "${APP_IMAGE:?Missing approved image reference}"
: "${IMKERVEREIN_INSTANCE_ID:?Missing deployment identity}"
if ! printf '%s\n' "$APP_IMAGE" | grep -Eq '^ghcr\.io/derbunman/imkerverein([:-][^@ ]+)?@sha256:[0-9a-f]{64}$'; then
    echo "Refusing deployment: application image must be approved and digest-pinned." >&2
    exit 1
fi
for volume in imkerverein-prod-postgres imkerverein-prod-media-public imkerverein-prod-media-private imkerverein-prod-caddy-data imkerverein-prod-caddy-config; do
    actual="$(docker volume inspect --format '{{ index .Labels "imkerverein.instance" }}' "$volume")"
    if [ "$actual" != "$IMKERVEREIN_INSTANCE_ID" ]; then
        echo "Refusing deployment: unexpected volume identity for $volume." >&2
        exit 1
    fi
done
