# Recompile upstream gosu with a supported, digest-pinned Go toolchain.
# Keep the PostgreSQL entrypoint and on-disk major version unchanged.
FROM golang:1.27-trixie@sha256:0927a69e8e51ee2a7c8a9eebd81faf0dc9b363f3192a7e84f8c9b41635565f3c AS gosu-builder
ENV GOTOOLCHAIN=local CGO_ENABLED=0
WORKDIR /build
RUN git clone --depth 1 --branch 1.20 https://github.com/tianon/gosu.git . \
    && test "$(git rev-parse HEAD)" = "29b939aa5bd4dc588af765b8248f6e39150d2565" \
    && go version \
    && go build -mod=readonly -trimpath -ldflags="-s -w" -o /out/gosu . \
    && /out/gosu --version

FROM postgres:17-trixie@sha256:97fb53376be3e4fb1a8a61421daa69dcc3bf2fa39bda3259f5245f9a455af1a9
RUN apt-get update \
    && DEBIAN_FRONTEND=noninteractive apt-get upgrade -y --no-install-recommends \
    && apt-get purge -y dirmngr gnupg gnupg-l10n gpg gpg-agent gpgconf gpgsm \
    && rm -rf /var/lib/apt/lists/*
COPY --from=gosu-builder /out/gosu /usr/local/bin/gosu
RUN gosu --version && test "$(gosu postgres id -un)" = postgres
