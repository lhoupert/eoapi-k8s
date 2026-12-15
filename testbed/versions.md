# Pinned versions

Read from the running pods (`imageID`) and the fetched chart archives on 2026-12-15. The runs used the develop testbed (`C0`–`C3`, `no-aud`, `ep`). The eoapi chart comes from the source in this checkout, eoapi-k8s `develop` at `7899ba6` plus this branch's docs commits. Its images are the tags in develop's `values.yaml` unless `values/base.yaml` pins a digest.

## Tools

| Tool | Version |
|---|---|
| kind | v0.32.0 |
| kubectl | v1.36.1 |
| helm | v4.1.4 |
| Python on the host, for `scripts/suite.py` and `scripts/kcprobe.py` | 3.13, PyJWT with `cryptography` |

## Charts

Fetched by `scripts/fetch-charts` into `.work/charts/` (no `helm repo add`, except to build the eoapi chart's subcharts).

| Chart | Version | Source | sha256 of the archive |
|---|---|---|---|
| eoapi | source, develop `7899ba6` | this checkout, `charts/eoapi` | n/a |
| traefik | 42.4.1 (Traefik v3.7.19), with `docs/traefik-values.yaml` | `https://traefik.github.io/charts` | `80ea7246b74d5bcd1f86ac598feca6ba516a110dc0ad9e95dfda28d933b4acdb` |
| cloudnative-pg | 0.29.2 (operator 1.30.2), the same pin as develop's `scripts/deployment.sh` | `https://cloudnative-pg.github.io/charts` | `9df3f074ecaa8af10277ad155899470618ea9a565d7c7c48187bdc7887655960` |
| oauth2-proxy | 10.7.4 | `https://oauth2-proxy.github.io/manifests` | `e860a4d4e758a584120d62c00363f15c5067f09167d19846be6034b696e1f19c` |
| stac-auth-proxy | 1.4.0 | subchart of the eoapi chart | (OCI digest `sha256:3852d8eedaefffbf88e979636f5b8ee087c7cc354415367cdefbe83bb674cdb4`) |

## Images (running, C3 `ep`)

| Image | Tag | Digest | Pinned by |
|---|---|---|---|
| `docker.io/traefik` | v3.7.19 | `sha256:a6c0194dda77bcb804824580f36fa7edc56e315b1acfe933366c8b52844a78a4` | chart default |
| `ghcr.io/cloudnative-pg/cloudnative-pg` | 1.30.2 | `sha256:f96f6be3d81ec93819b443c665c575c609342fca840df90d4d87dae314a5b913` | chart default |
| `ghcr.io/cloudnative-pg/postgis` | 16-3.7-standard-bookworm | `sha256:3979190c960f8989c77e7fdacff6ae67a1b43003b78b0819f16ab519371a6bb9` | eoapi chart default |
| `ghcr.io/stac-utils/stac-fastapi-pgstac` | 7.4.3 | `sha256:0e716e5d880a5312067e17574645f398b404d3182a6cbcab24c79a57ec7ee54e` | eoapi chart default |
| `ghcr.io/developmentseed/tipg` | 1.7.0 | `sha256:abae8b77f6be63787e081b8e7af663bfb5bdefd8a750892b58702c7af9a0c162` | eoapi chart default |
| `ghcr.io/stac-utils/titiler-pgstac` | 3.2.2 | `sha256:047f4e85140c101d5b2c7900973f1d4a62073f55ca947b81edd32f2cacb2f8a6` | `values/base.yaml` |
| `ghcr.io/radiantearth/stac-browser` | 5.2.1 (linux/amd64 manifest; no arm64 build, emulated on Apple silicon) | `sha256:1be2ca61abd8aa9f212c4ad9c7ba22e1d5e4cac22339fe5c78b0c3c4746c4321` | `values/base.yaml` |
| `docker.io/nginx/nginx-unprivileged` (doc server) | 1.31.11-alpine-slim | `sha256:9a8911e851d2d43483d4972312b9b46da6f05afb5ac5d28e77ddcf0710d829dc` | eoapi chart default |
| `ghcr.io/stac-utils/pgstac-pypgstac` | v0.10.2 | `sha256:71bb2db9277df41bcd29e2f7e90a37ffb17f3c3b73266309b2dd29713d77b321` | eoapi chart |
| `ghcr.io/developmentseed/stac-auth-proxy` | v1.4.0 | `sha256:65e367a6bfb2f148a44d5688b82d24f055b2f3cd95979824fe2ae31512a84889` | `values/proxy.yaml` |
| `quay.io/oauth2-proxy/oauth2-proxy` | v7.15.6 | `sha256:c3415e8660af553f5e18f5d90db050614c02493c0ac6260ac59442f6d9b12048` | `values/oauth2-proxy.yaml` (page-sync) |
| `quay.io/keycloak/keycloak` | 26.8.2-2 | `sha256:c68e286cacd87b942ac1939a0a1481461109d6acd3a57dc496969a319a76bbf0` | `manifests/keycloak.yaml` |
| `nginx` (echo backend `tb-echo`) | 1.29-alpine | `sha256:5616878291a2eed594aee8db4dade5878cf7edcb475e59193904b198d9b830de` | `manifests/echo.yaml` |

The full `image`/`imageID` list is in the evidence folder (`images-C3-ep.tsv`). The 0.18.1 + PGO + Traefik 43.0.0 pins of the earlier runs are in this file's git history.
