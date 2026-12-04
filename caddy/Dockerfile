FROM caddy:2.11.9-builder AS builder
# The WAF module is pinned: without a version, xcaddy builds whatever release is newest at build time.
# Dependabot can't see this line; check https://github.com/corazawaf/coraza-caddy/releases when updating Caddy.
RUN xcaddy build --with github.com/corazawaf/coraza-caddy/v2@v2.6.2

FROM caddy:2.11.9-alpine
COPY --from=builder /usr/bin/caddy /usr/bin/caddy
