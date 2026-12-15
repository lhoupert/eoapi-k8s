# Testbed design: ForwardAuth gate and STAC Auth Proxy on kind

Goal: prove `docs/private-api.md` gate-only (the page's main path) and layered (gate plus stac-auth-proxy on `/stac`), with a real IdP and synthetic names. Expectations are fixed in `expected-codes.md` before any run.

## Components

Pins are confirmed in S1 (pins and renders, before any cluster) and recorded in `versions.md`. Multi-arch images are pinned by their **index** digest, so the fork works on amd64 and arm64.

Proven in earlier runs of this recipe: kind v0.32.0 (`kindest/node:v1.36.1`), Traefik v3.8.0 (chart 43.0.0), oauth2-proxy v7.15.6 (chart 10.7.4), PGO 6.0.3, eoapi-k8s 0.18.1 (published chart), nginx 1.29-alpine (echo).

On develop (since 2026-12-15) the setup is Traefik v3.7.19 (chart 42.4.1) with `docs/traefik-values.yaml`, the CloudNativePG operator (chart 0.29.2) and the eoapi-k8s chart source; `versions.md` is re-resolved after the first develop run.

To confirm in S1:
- stac-auth-proxy 1.4.0 (chart default): index digest, and the PyJWT version inside the image. Source read at `main` is byte-identical to the 1.4.0 wheel.
- Keycloak `quay.io/keycloak/keycloak`: an immutable build tag plus index digest, not a release tag (release tags are rebuilt). Candidate: `26.8.2-2` (arm64 present). It must be at least 14 days old.
- The STAC Browser image is amd64-only; the README says it runs under emulation on Apple silicon.

Sizing: Keycloak requests 250m / 768Mi, limit 1Gi; stac-auth-proxy requests 100m / 128Mi (the chart default of 500m is overridden). One cluster at a time.

## Isolation

- Cluster `authspike-tb1`. The caller exports `KUBECONFIG=<task folder>/kube/authspike-tb1.yaml` (outside the repo); the scripts stop on any other path. `./testbed` exports `HELM_CACHE_HOME`, `HELM_CONFIG_HOME`, `HELM_DATA_HOME` under `.work/`. Every kubectl and helm call passes the literal context `kind-authspike-tb1`, and before every batch a guard checks that the current context is `kind-authspike-tb1` and the API server is `https://127.0.0.1:18160`.
- Charts are fetched with `--repo` or as OCI references. No `helm repo add`.
- `testbed/.gitignore` ignores `.work/`. `up` refuses to start unless `git check-ignore -q testbed/.work/secrets.env` succeeds.
- The whole `./testbed` entry runs as one unsandboxed command (docker, kind, kubectl, helm and host-side HTTP to localhost). The README says so.

Host ports, all on 127.0.0.1:

| Host port | Target |
|---|---|
| 18101 | Traefik `web` |
| 18143 | Traefik `websecure` |
| 18160 | kind API server (`networking.apiServerAddress: 127.0.0.1`, `apiServerPort: 18160`) |
| 18180 | Keycloak NodePort 30180 |

Before `kind create`, `up` checks that all four ports are free. After it, `up` asserts that the kubeconfig server is exactly `https://127.0.0.1:18160`.

Host-side clients never depend on DNS or proxy variables: curl uses `--resolve <name>:<port>:127.0.0.1`, httpx uses a fixed transport with `trust_env=False`.

## Issuer: one string everywhere

`iss` = `http://keycloak.localtest.me:18180/realms/eoapi-test`.

- Keycloak runs with `KC_HOSTNAME=http://keycloak.localtest.me:18180` (hostname v2, full URL), so tokens and discovery always carry that issuer, whatever the request host.
- **Host**: pinned to 127.0.0.1 by the clients, then the kind port mapping, then the NodePort.
- **Pods**: CoreDNS `rewrite name exact keycloak.localtest.me keycloak.auth.svc.cluster.local`, applied in this cluster only, sends the name to Service `keycloak` (port 18180 → 8080). The same URL therefore works in oauth2-proxy, stac-auth-proxy and probe pods.

Why this approach:
- oauth2-proxy keeps the page's values; only `oidc-issuer-url` differs.
- The testbed does not set `OIDC_ISSUER`. stac-auth-proxy 1.4.0 has it (`config.py`), but `KC_HOSTNAME` pins the issuer, so the testbed never exercises it. The page keeps any `OIDC_ISSUER` clause as "not tested".

Rejected alternatives:
- `hostAliases`: subchart support unknown.
- Dynamic backchannel URLs: extra oauth2-proxy flags.
- An in-cluster issuer: edits to the host's `/etc/hosts`.

`OIDC_DISCOVERY_INTERNAL_URL` is set explicitly to the internal Service name.

Row I-1, at the start of every `suite`, checks that the host, the pods and the token all see the same issuer. **If I-1 fails, the run stops.**

## Realm `eoapi-test`

The realm is defined in `keycloak/realm.json`, with no credentials. `sslRequired: none` (test only).

- **Group** `eoapi-users`.
- **Role** `eoapi-writer`.
- **Client scopes.** Because `realm.json` lists client scopes, it defines the built-ins it needs itself:
  - `basic` (with its `sub` mapper) and `email` (with `email` and `email_verified` mappers);
  - `eoapi-groups`: groups mapper, full path off, claim `groups`, access and ID token;
  - `eoapi-groups-path`: the same mapper with full path on;
  - `eoapi-audience`: audience mapper, Included Custom Audience `eoapi-api`, access token on, **ID token off** (set explicitly);
  - `other-audience`: the same with Included Custom Audience `other-api`;
  - `eoapi:write`: optional, role scope mapping `eoapi-writer`.
  - All testbed scopes except `eoapi:write` and `email` have `include.in.token.scope: false`, so the `scope` claim can be asserted exactly.
- **Clients**
  - `eoapi-api`: enabled, every flow off (standard, implicit, direct grant, service accounts, device). It is oauth2-proxy's `client-id`. The audience comes from the custom-audience mapper, so it does not depend on this client's state.
  - `testbed-cli`: public, direct grant (test only). Default scopes `basic`, `email`, `eoapi-groups`, `eoapi-audience`; `eoapi:write` optional.
  - `other-app`: like `testbed-cli`, with `other-audience` instead of `eoapi-audience`.
  - `noaud-app`: like `testbed-cli` without any audience scope.
  - `other-app-aud`: like `testbed-cli` without `eoapi:write`.
  - `path-app`: like `testbed-cli` with `eoapi-groups-path` instead of `eoapi-groups`.
- **Users** (`@example.org`, each with `firstName`, `lastName`, `email`; passwords non-temporary)
  - alice: in the group, with `eoapi-writer`.
  - bob: in the group.
  - carol: no group.
  - dave: in the group, `emailVerified: false`.
- Each refused token differs from alice's in one claim only. Tokens are RS256 and last 900 s.

**Claims proven before any cluster.** S1 starts the pinned Keycloak alone (`docker run` on 127.0.0.1:18180, same `KC_HOSTNAME`, same `realm.json`) and checks the full claims table in `expected-codes.md`, plus the issuer string. A mismatch is fixed in `realm.json`; a claims cell changes only through a dated change-log entry. The container is removed before `kind create`; that standalone check is not part of the published testbed. To confirm there, not assumed: built-in scopes when `clientScopes` is listed, the direct-grant behaviour of users without profile fields, and `${ENV}` placeholder support in the realm import.

**Secrets and tokens.**
- `up` generates passwords into `.work/secrets.env` (mode 600) and a Kubernetes Secret.
- Passwords reach Keycloak as `${ENV}` placeholders in `realm.json`, filled from that Secret, so a pod restart re-imports them. If placeholders are not supported at the pinned version, `up` sets them through the admin API on every run, not only on first install.
- The bootstrap admin (generated password, same file) is used for that fallback and for the read-only `eoapi:write` mapping check. Nothing else uses the admin API.
- Tokens stay in memory, travel on stdin (`curl -H @-`), and appear in logs as hashes only.

## Token handling

- Tokens are minted per config, after that config's readiness poll, never reused across configs.
- At mint time, `suite` records the Keycloak pod UID and the JWKS `kid`. Before each request group it checks both again. On a change, the group is void (recorded as a failure, not a pass), tokens are re-minted, and the restart is reported.
- Before each request: `exp - now >= 60 s`, and the token's `kid` is in the live JWKS.
- Each group of refusal rows starts and ends with a K-alice positive from the same mint. If either bracket fails, the group is void.
  - C1, C2, C3: GET `/stac/collections`, expected 200.
  - C3 `no-aud`: GET `/raster/healthz` (gated, outside the proxy), expected 200, because `/stac` refuses K-alice there (M-1).
  - C2 `no-aud`: no route validates a token and accepts K-alice, so the bracket is replaced by the per-request `exp`, `kid` and pod-UID checks.
- At the start of each config, `suite` records the host clock and the kind node clock (`docker exec <cluster>-control-plane date`). A skew above 5 s stops the run.
- Forged tokens (F rows) take the exact payload of the K-alice-w token that was accepted just before (W-4), and change only header and signature.

## Gate files come from the page

The gate manifests (Middlewares `auth`, `edge`, `refuse`, IngressRoute `refuse-basic`), the NetworkPolicies (`default-deny-ingress`, `allow-traefik-same-ns-cnpg`, as `netpol.yaml`), `values/gate.yaml` and `values/oauth2-proxy.yaml` are generated from the main-path code blocks of `docs/private-api.md` (`TB_PAGE` points `page-sync` at another copy). The optional CORS block is not applied and stays "not tested". The testbed installs Traefik in ns `traefik` and the CloudNativePG operator in ns `cnpg-system`, so the NetworkPolicy selectors need no substitution. `scripts/page-sync` applies a declared substitution list and nothing else:

| Page value | Testbed value |
|---|---|
| `eoapi.example.com` | `eoapi.localtest.me` |
| the page's issuer URL | `http://keycloak.localtest.me:18180/realms/eoapi-test` |
| `your-api-audience` | `eoapi-api` |
| `your-group` | `eoapi-users` |
| image tags | the digests in `versions.md` |

`page-sync --check` fails on any other difference between the generated files and the committed ones. It runs before every proof run and again after each page revision. Testbed-only objects (echo Ingress, probe pods) live in separate files that copy the page's annotation value from the generated values.

## Install order (`./testbed up`)

0. Preflight: `.gitignore` check, ports free, `page-sync --check`. A stale kubeconfig (no reachable cluster) makes `up` recreate the cluster.
1. `kind create` with the pinned API port. Apply a full templated Corefile (idempotent), restart CoreDNS and wait for it.
2. Traefik chart 42.4.1 with the page's `docs/traefik-values.yaml` and `values/traefik.yaml` (hostPort 80/443, `maxSurge: 0`; variant `ep` adds `values/traefik-ep.yaml`), then the CloudNativePG operator (chart 0.29.2, ns `cnpg-system`).
3. Keycloak in ns `auth` (`start-dev --import-realm`, test only), readiness probe on the realm discovery URL. I-1 and the `eoapi:write` mapping read-back (see W-3) run at the start of `suite`, not here.
4. oauth2-proxy in ns `auth`, with `client-id=eoapi-api` and a random cookie secret.
5. Gated config: apply the gate manifests before the chart.
6. eoapi-k8s from the chart source in this checkout (develop) with the config's values files. No `--wait`, then `kubectl wait`.
7. Gated config: `netpol.yaml` and the echo Ingress. Ungated config: only now (after the chart upgrade has removed the annotation) delete the gate manifests, `netpol.yaml` and the echo Ingress, so no route points at a missing Middleware.
8. Seed through the database (psql on the CloudNativePG primary of Cluster `eoapi-db`, never through a gated path): the chart samples, `public-demo`, `confidential-demo`, `spike_points`, an empty `testbed-writes`, `tb-scratch`, and a synthetic COG at `/data`.
9. Readiness poll: anonymous GET `/stac/collections` until it shows the config's sentinel (C0: 200 without the proxy marker; C1: 401 G; C2: 200 with the proxy marker; C3: 401 G), at most 120 s. Then I-2.
10. Write `.work/state.json` as a run record only (versions, timings, hashes).

`./testbed down` runs `kind delete cluster --name authspike-tb1` against `$KUBECONFIG`, exits 0 if the cluster is absent, and clears `state.json`. A release left `failed` is recovered by the next `up` (upgrade), never by deleting other objects.

`./testbed smoke`: ports, pinned resolution, clock skew, Keycloak discovery from the host, one anonymous request per route. It fails with a clear message.

## Configs

`./testbed up --config C0|C1|C2|C3 [--variant no-aud]` upgrades in place.

| Config | Values files | Gate manifests | Proxy |
|---|---|---|---|
| C0 | `base.yaml`: chart defaults plus testbed base values (Traefik class, host `eoapi.localtest.me`, sizing, digests, samples, **transactions switched on by the testbed**) | none | off |
| C1 | `base` + `gate.yaml` | applied | off |
| C2 | `base` + `proxy.yaml` + `proxy-audience.yaml` | none | on |
| C3 | `base` + `gate` + `proxy` + `proxy-audience` | applied | on |

`proxy.yaml` sets:
- the proxy on, with its own Ingress off, and `stac.ingress.enabled: true`;
- `UPSTREAM_URL` and both discovery URLs;
- `DEFAULT_PUBLIC "true"`;
- `PRIVATE_ENDPOINTS`: the five default write patterns, each of their nine methods paired with `eoapi:write`.

`proxy-audience.yaml` holds only `ALLOWED_JWT_AUDIENCES=eoapi-api`.

`stac.overrideRootPath` is not set: render control RC-1 shows it changes nothing.

**Variant `no-aud`** (on C2 and C3) omits `proxy-audience.yaml`. It never overrides the key with `null`: the subchart renders that as the string `"null"`, which the proxy reads as the audience list `["null"]`. I-2 asserts that the env var is absent from the live Deployment.

**Expected state.** I-2 compares the live cluster with the expected state per config committed in `expected-codes.md`, not with `state.json`.

## Proof runs

Two fresh clusters:
1. `up --config C0`, then `suite` on C0, C1, C2, C3, C2 `no-aud`, C3 `no-aud`, in place.
2. `up --config C3` on a fresh cluster (what a reader does), `suite` on C3 first, then C0, C1, C2 and the variants.

Measured: about 4 min for a first `up` (232 s and 256 s on two fresh clusters), about 25 s for an in-place `up`, about 20 min per full pass. Waits are bounded and generous.

## Publishing

`testbed/` is meant for a public fork. It holds synthetic names only, no credentials, tokens, keys or kubeconfigs.

- `.work/` is gitignored and never exported.
- Notes and rows kept outside `testbed/` are not published.
- Export to the fork is by explicit file allowlist, never `git add -A`. Before each push, a scan for JWT and PEM patterns, home paths, `kubeconfig`, `secrets.env` and private hostnames must come back empty.

## Stop rules

- I-1 fails: stop.
- The readiness sentinel is not reached in 120 s, or I-2 fails: stop.
- The `proxy` Server-Timing canary (I-3) fails on C2: stop; layer attribution is impossible until resolved by a dated change-log entry.
- The `eoapi:write` mapping is absent on read-back: `realm.json` is wrong; stop and fix it (not a finding).
- `eoapi:write` is issued without the role while the mapping is present: report it, take W-3 branch b, continue the run. The page's layered steps stay blocked until their wording says who can obtain the scope.
- Clock skew above 5 s: stop.
- A command would touch `~/.kube/config`, a port outside 18100-18199, or another cluster: stop.
- The same check fails 3 times: stop and report.
- Expected cells change only through a dated change-log entry, before the run that uses them.
