# Build standard upstream Caddy with reviewed, locked dependency security updates.
FROM golang:1.27-trixie@sha256:9e90ede802d84ae4c908cea5ebd9751386bd5c925d94e51c45b38844341e4e50 AS caddy-builder
ENV GOTOOLCHAIN=local CGO_ENABLED=0
WORKDIR /src
RUN git clone --depth 1 --branch v2.11.9 https://github.com/caddyserver/caddy.git . \
    && test "$(git rev-parse HEAD)" = "0d98caea58f794f88e709b1bef2880996a471bca"
COPY caddy-security.patch /tmp/caddy-security.patch
RUN git apply --unidiff-zero --check /tmp/caddy-security.patch \
    && git apply --unidiff-zero /tmp/caddy-security.patch \
    && sha256sum go.mod go.sum > /tmp/locked-modules.sha256 \
    && go mod download \
    && go mod verify \
    && go build -mod=readonly -trimpath -ldflags="-s -w" -o /out/caddy ./cmd/caddy \
    && sha256sum -c /tmp/locked-modules.sha256 \
    && go version -m /out/caddy > /tmp/build-info \
    && cat /tmp/build-info \
    && grep -E 'github.com/klauspost/compress[[:space:]]+v1\.20\.2[[:space:]]' /tmp/build-info \
    && grep -E 'golang.org/x/net[[:space:]]+v0\.64\.0[[:space:]]' /tmp/build-info

FROM caddy:2-alpine@sha256:003a97808e781aa9f7e75cc2f43d34d461099031faf5e20faefb9f61126836f0 AS caddy-runtime
LABEL org.opencontainers.image.source="https://github.com/DerBunman/imkerverein"
RUN apk upgrade --no-cache
COPY --from=caddy-builder /out/caddy /usr/bin/caddy
RUN caddy version && caddy list-modules
