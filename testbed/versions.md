# Pinned versions

> **Stale for develop.** These are the pins of the 0.18.1 + PGO + Traefik 43.0.0 runs. The develop testbed installs Traefik 42.4.1, CloudNativePG 0.29.2 and the chart source; re-resolve this file from the running pods after the first develop run.

Resolved on 2026-12-02. Multi-arch images are pinned by their **index** digest, so the same pin works on amd64 and arm64. Chart image tags come from the published `eoapi` 0.18.1 chart archive, not from the git source (the two differ, for example on `alpine/kubectl`).

## Tools

| Tool | Version |
|---|---|
| kind | v0.32.0 |
| kubectl | v1.36.1 |
| helm | v4.1.4 |
| Python on the host, for `scripts/kcprobe.py` | 3.13, PyJWT 2.12.1 with `cryptography` |

## Charts

Fetched by `scripts/fetch-charts` into `.work/charts/`, with `--repo` or an OCI reference (no `helm repo add`).

| Chart | Version | Source | sha256 of the archive |
|---|---|---|---|
| eoapi | 0.18.1 | `https://devseed.com/eoapi-k8s/` | `98202e2d1cd184306b4bce05a0110b59c6417f1a71ae52dc95fcd5e6abd0d863` |
| traefik | 43.0.0 (Traefik v3.8.0) | `https://traefik.github.io/charts` | `29cbf019c5e013d9455c89fa29be66d2dd9007c84ed51b969220225fd1b7983c` |
| oauth2-proxy | 10.7.4 | `https://oauth2-proxy.github.io/manifests` | `e860a4d4e758a584120d62c00363f15c5067f09167d19846be6034b696e1f19c` |
| pgo | 6.0.3 | `oci://registry.developers.crunchydata.com/crunchydata/pgo` (OCI digest `sha256:0d27d9923c7393a77e1d0b9e31344d30873b1ca2c513f0f93d62764801eec7a2`) | `0a119bee2fbb4be419e42f465659c88c13868343ed024d33f9ea65fc7af4609e` |
| stac-auth-proxy | 1.4.0 | subchart bundled in eoapi 0.18.1 | (inside the eoapi archive) |

## Images

| Image | Tag | Index digest | Platforms checked |
|---|---|---|---|
| `kindest/node` | v1.36.1 | `sha256:3489c7674813ba5d8b1a9977baea8a6e553784dab7b84759d1014dbd78f7ebd5` | amd64, arm64 |
| `quay.io/keycloak/keycloak` | 26.8.2-2 (immutable build tag, pushed 2026-11-12) | `sha256:c68e286cacd87b942ac1939a0a1481461109d6acd3a57dc496969a319a76bbf0` | amd64, arm64 |
| `docker.io/traefik` | v3.8.0 | `sha256:00c9734983e74ae35a1fc18eaee9e9da13f3dde95c4e45b3b8c3b60e0dbd2d17` | amd64, arm64 |
| `quay.io/oauth2-proxy/oauth2-proxy` | v7.15.6 | `sha256:c3415e8660af553f5e18f5d90db050614c02493c0ac6260ac59442f6d9b12048` | amd64, arm64 |
| `ghcr.io/developmentseed/stac-auth-proxy` | v1.4.0 (PyJWT 2.15.1 inside; package `stac-auth-proxy` 1.4.0) | `sha256:65e367a6bfb2f148a44d5688b82d24f055b2f3cd95979824fe2ae31512a84889` | amd64, arm64 |
| `ghcr.io/stac-utils/stac-fastapi-pgstac` | 7.4.0 | `sha256:08fc16f6d536d36d8b07fe031275794ca04d07db942e0d08ac30bd14f7eb010b` | amd64, arm64 |
| `ghcr.io/stac-utils/titiler-pgstac` | 3.2.2 | `sha256:047f4e85140c101d5b2c7900973f1d4a62073f55ca947b81edd32f2cacb2f8a6` | amd64, arm64 |
| `ghcr.io/developmentseed/tipg` | 1.6.1 | `sha256:30b88f2a6b73317b7221da2eadbbf4bc44cdfc6f0db1d106fbc72264fa9fc1db` | amd64, arm64 |
| `ghcr.io/stac-utils/pgstac-pypgstac` | v0.10.2 | `sha256:71bb2db9277df41bcd29e2f7e90a37ffb17f3c3b73266309b2dd29713d77b321` (already pinned by the chart) | amd64, arm64 |
| `ghcr.io/radiantearth/stac-browser` | 5.2.1 | `sha256:15c924ccceae6cd1bfadbc5a40067024ed3006cad22786ac153510e036a2ee6b` | **amd64 only**; runs under emulation on Apple silicon. Its amd64 manifest is `sha256:1be2ca61…` |
| `nginx/nginx-unprivileged` (chart doc server) | 1.31.10-alpine-slim | `sha256:fb5a2e7312fbeb24915eae41ed734b0ad0dcb1d58c25fd02087a09f548905c7c` | amd64, arm64 |
| `alpine/kubectl` (chart hooks) | 1.37.2 | `sha256:06c6e028a77b54849182acb93e77f91f6312db02c6232e053212add91309349a` | amd64, arm64 |
| `nginx` (echo backend `tb-echo`) | 1.29-alpine | `sha256:5616878291a2eed594aee8db4dade5878cf7edcb475e59193904b198d9b830de` | amd64, arm64 |
| `curlimages/curl` (probe pods) | 8.17.0 | `sha256:935d9100e9ba842cdb060de42472c7ca90cfe9a7c96e4dacb55e79e560b3ff40` | amd64, arm64 |

PGO 6.0.3 names these images in its chart (`relatedImages`), by tag. The digests were resolved from `registry.developers.crunchydata.com/crunchydata` on the same day:

| Image | Index digest | Platforms |
|---|---|---|
| `crunchy-postgres-gis:ubi9-16.15-3.4-2633` | `sha256:616d22a3aaaad00f451c9f6836388239b7bf576e04e1f1283289ebd428cbae67` | amd64, arm64 |
| `crunchy-pgbouncer:ubi9-1.25-2633` | `sha256:67f0b1ba4d6a338ebaf0f1716adb22483cf846e37b01b2d2f9e6aba352387d57` | amd64, arm64 |
| `postgres-operator:ubi9-6.0.3-0` | `sha256:95a28ae077f0905b0516d73a33d22a86a44b2e817cc4f102ed9ec7c4bf9cd83b` | amd64, arm64 |

The pairing of Traefik chart 43.0.0 with Traefik v3.8.0, and of oauth2-proxy chart 10.7.4 with v7.15.6, is carried over from earlier runs of this recipe. It was not re-read from the chart archives here.

## Age

The Keycloak build tag was 20 days old when pinned. Traefik chart 43.0.0 was released on 2026-11-24, 8 days before pinning; it is kept because the page was proven on it.
