# Expected codes (red first)

These expectations were fixed before any run. The suite compares each run against this file. An expected cell may change only through a dated entry in the change log at the end, written before the run that uses it. A run that disagrees is recorded as a failure; the cell is not edited to match.

## Legend

**Configs** (see `DESIGN.md`)

| Config | Contents |
|---|---|
| C0 | Chart defaults plus testbed base values. Transactions are switched on by the testbed; this is not a chart default |
| C1 | Gate only |
| C2 | stac-auth-proxy only |
| C3 | Gate plus stac-auth-proxy |

`no-aud` is a variant of C2 and C3 without `proxy-audience.yaml`. `ep` is a variant of C1 and C3 that also gates the `websecure` entrypoint (`values/traefik-ep.yaml`, the page's list) and adds the unannotated Ingress `tb-open`.

**Ports.** Traefik runs with the page's `docs/traefik-values.yaml`, so `web` (18101) answers every request with the HTTPS redirect and never reaches a router's middlewares. Every row runs on `websecure` (18143, `-k`, pinned resolution) unless it names 18101; rows on 18101 test only the redirect.

**Who answers**

| Mark | Layer |
|---|---|
| G | the gate (oauth2-proxy via Traefik ForwardAuth, or the `refuse-basic` route) |
| P | stac-auth-proxy |
| A | the application |

Rows assert the status and the answering layer, not message text. The layer is checked as follows:
- **Proxy marker**: a `Server-Timing` header with an entry named `proxy`, matched by name (the app may send its own `Server-Timing`). In C2 and C3, every A cell on `/stac` (an answer the proxy passed through) must carry it. G cells and every response in C0 and C1 must not. The proxy's own refusals and its CORS preflight answers do not carry it (change log, 2026-12-03).
- **Proxy refusal shape** (P cells): `Content-Type: application/json`, a JSON object whose only key is `detail` (a string), and a `WWW-Authenticate` header starting with `Bearer`. Gate refusals carry no JSON `detail`.
- **Body markers** for 200s, so a 200 from the wrong backend (the doc-server catch-all at `/`) fails:

| Route | Marker |
|---|---|
| `/stac/collections` | JSON with a `collections` array containing `public-demo` |
| `/vector/collections` | JSON with a `collections` array |
| `/raster/healthz` | JSON object (key set frozen in S1) |
| `/browser/` | HTML with the STAC Browser root element (string frozen in S1) |
| `/` | HTML from the doc server, not JSON (string frozen in S1) |

- **Write effects**: every row that sends a write checks the database through psql afterwards. Accepted create: the item is present. Accepted delete: absent. Refused or "never 2xx": nothing changed (`testbed-writes` has no new id, and the `tb-scratch` rows hash the same as before the row). A 4xx/5xx with a changed database fails the row.

**Where each expectation comes from**

| Tag | Source |
|---|---|
| [p] | Proven for the gate in earlier runs of this recipe (another IdP) |
| [s] | Read from stac-auth-proxy source (identical to the 1.4.0 wheel); image confirmed in S1 |
| [r] | Rendered with `helm template`; re-rendered on the published chart in S1 |
| [f] | Forecast, never run |

- `n/a` means the row does not run in that config.
- "never 2xx" rows fail on any 2xx.
- Token rules (per-config mint, 60 s margin, `kid` check, K-alice brackets around refusal groups) are in `DESIGN.md` under "Token handling". A void group is a failure.

## Tokens and claim assertions (KC)

Every token is decoded and its signature verified against the live realm JWKS before it is used. Common to all:
- `iss == http://keycloak.localtest.me:18180/realms/eoapi-test`;
- header `alg == RS256`, and `kid` is in the JWKS;
- `exp - iat == 900`, and `exp - now >= 60` before each request;
- `sub` and `email` present.

`aud` is compared as a list (a single string counts as a one-element list); `scope` is compared as a set of space-separated values. Each token differs from **K-alice** in the respect shown in bold.

| Token | Client and scope requested | `aud` (exact) | `azp` | `typ` | `groups` | `scope` (exact set) | `email_verified` |
|---|---|---|---|---|---|---|---|
| K-alice | testbed-cli, default | `[eoapi-api]` | testbed-cli | Bearer | `["eoapi-users"]` | `{email}` | true |
| K-alice-w | testbed-cli, `eoapi:write` | `[eoapi-api]` | testbed-cli | Bearer | `["eoapi-users"]` | **`{email, eoapi:write}`** | true |
| K-bob | testbed-cli, default | `[eoapi-api]` | testbed-cli | Bearer | `["eoapi-users"]` | `{email}` | true |
| K-bob-w | testbed-cli, `eoapi:write` | `[eoapi-api]` | testbed-cli | Bearer | `["eoapi-users"]` | **`{email}` (branch a) / `{email, eoapi:write}` (branch b)** | true |
| K-carol | testbed-cli, default | `[eoapi-api]` | testbed-cli | Bearer | **absent or `[]`** | `{email}` | true |
| K-dave | testbed-cli, default | `[eoapi-api]` | testbed-cli | Bearer | `["eoapi-users"]` | `{email}` | **false** |
| K-other | other-app, default | **`[other-api]`** | other-app | Bearer | `["eoapi-users"]` | `{email}` | true |
| K-noaud | noaud-app, default | **absent** | noaud-app | Bearer | `["eoapi-users"]` | `{email}` | true |
| K-otheraud | other-app-aud, default | `[eoapi-api]` | **other-app-aud** | Bearer | `["eoapi-users"]` | `{email}` | true |
| K-path | path-app, default | `[eoapi-api]` | path-app | Bearer | **`["/eoapi-users"]`** | `{email}` | true |
| K-id | ID token, testbed-cli, `openid` | **`[testbed-cli]`** | testbed-cli | **ID** | `["eoapi-users"]` | n/a | true |

- K-path is the only token with `groups` in the path form.
- A failed claim assertion fails the row before any request is sent.
- The whole table is checked first against a standalone Keycloak in S1 (see `DESIGN.md`).

**Probes** (Keycloak only, no eoAPI request)

| Probe | Request | Pass |
|---|---|---|
| K-otheraud-w | other-app-aud requests `eoapi:write` | `invalid_scope`, or a token without `eoapi:write`. A token that carries it is a finding |
| K-api-pw | password grant with `client_id=eoapi-api` | error (no token) |
| K-api-cc | client-credentials grant with `client_id=eoapi-api` | error (no token) |
| K-map | admin API, read-only: client scope `eoapi:write` has realm role `eoapi-writer` in its scope mappings | present. Absent: stop and fix `realm.json` |

## Expected live state (I-2)

I-2 compares the live cluster with this table, after the readiness poll and before any row. `state.json` is a run record and is not compared. Service names are those of release `eoapi` in ns `eoapi`, confirmed by the S1 render.

| Item | C0 | C1 | C2 | C3 |
|---|---|---|---|---|
| Backend of the `/stac` path on the chart Ingress | STAC Service | STAC Service | proxy Service | proxy Service |
| `router.middlewares` annotation on the chart Ingress(es) | absent | the page's value | absent | the page's value |
| Echo Ingress `tb-echo` (same annotation) | absent | present | absent | present |
| Middlewares `auth`, `edge`, `refuse` | absent | present | absent | present |
| The page's NetworkPolicies `default-deny-ingress`, `allow-traefik-same-ns-cnpg` | absent | present | absent | present |
| CloudNativePG Cluster `eoapi-db`: condition Ready True | yes | yes | yes | yes |
| Traefik args: `web` redirects to `websecure`; `websecure` middlewares exactly `hsts@file` (variant `ep`: `hsts@file,eoapi-auth@kubernetescrd,eoapi-edge@kubernetescrd`) | yes | yes | yes | yes |
| IngressRoute `refuse-basic` | absent | present | absent | present |
| Middleware `auth` has no `authResponseHeaders` | n/a | yes | n/a | yes |
| Proxy Deployment, 1 ready replica | absent | absent | present | present |
| Proxy env `ALLOWED_JWT_AUDIENCES` | n/a | n/a | `eoapi-api` (variant `no-aud`: **absent**) | `eoapi-api` (variant `no-aud`: **absent**) |
| Proxy env `DEFAULT_PUBLIC` | n/a | n/a | `true` | `true` |
| Proxy env `PRIVATE_ENDPOINTS` | n/a | n/a | the committed value in `values/proxy.yaml` (nine methods, each with `eoapi:write`) | same |
| Proxy env `OIDC_DISCOVERY_URL` | n/a | n/a | `http://keycloak.localtest.me:18180/realms/eoapi-test/.well-known/openid-configuration` | same |
| Proxy env `OIDC_DISCOVERY_INTERNAL_URL` | n/a | n/a | `http://keycloak.auth.svc.cluster.local:18180/realms/eoapi-test/.well-known/openid-configuration` | same |
| Proxy env `UPSTREAM_URL` | n/a | n/a | the STAC Service on port 8080 | same |
| Proxy env `OIDC_ISSUER` | n/a | n/a | absent | absent |
| oauth2-proxy: issuer URL, `client-id=eoapi-api`, 1 ready replica | yes | yes | yes | yes |
| Keycloak: 1 ready replica, realm `eoapi-test` discovery answers | yes | yes | yes | yes |
| Ingress inventory in all namespaces | chart Ingress(es) only | chart + `tb-echo` (variant `ep`: + `tb-open`) | chart only | chart + `tb-echo` (variant `ep`: + `tb-open`) |
| `router.entrypoints` annotation on both chart Ingresses | absent | `websecure` (the page's step 3) | absent | `websecure` |

The exact Ingress names and the page's annotation value are frozen in S1 by a dated change-log entry.

## Render controls (no cluster, S1)

| Row | Render | Expected |
|---|---|---|
| RC-1 | `proxy.yaml` with and without `stac.overrideRootPath: ""` | the STAC container gets `--root-path=/stac` in both; the two renders are identical [r] |
| RC-2 | `proxy.yaml` with `stac.ingress.enabled: false` | the chart Ingress has no `/stac` path, only `/raster`, `/vector` and `/` [r] |
| RC-3 | C2 values with `ALLOWED_JWT_AUDIENCES: null` added | env value is the string `"null"` [r]. Shows why `no-aud` omits the file instead |
| RC-4 | C2 `no-aud` values | no `ALLOWED_JWT_AUDIENCES` env var at all |

A setting is called "required" on the page only where a control shows the failure without it; otherwise the page says "tested with".

## Infrastructure

| Row | Request | C0 | C1 | C2 | C3 | Needs |
|---|---|---|---|---|---|---|
| I-1 | Discovery `issuer` from the host (:18180), from a pod via the public name, and from a pod via the internal Service URL; then K-alice `iss` | all four equal | equal | equal | equal | KC [f]; stop rule |
| I-2 | Live state vs "Expected live state" | match | match | match | match | – |
| I-3 | Proxy marker canary: anonymous GET `/stac/collections` | 200, no `proxy` entry | 401 G, no entry | 200, `proxy` entry present | 401 G, no entry | – [s/f]; stop rule on C2 |

## Anonymous

- **Five routes**: `/`, `/stac/collections`, `/raster/healthz`, `/vector/collections`, `/browser/`.
- **Write**: `POST /stac/collections/testbed-writes/items`, a valid item with a unique id.
- **Write ops**: the committed list below. The live stac OpenAPI (read in-cluster from the STAC Service at `/api`) must list exactly these write operations, `POST /search` excluded; any difference fails A-3 and W-6. S1 checks the list against the pinned image before any cluster.

| # | Operation |
|---|---|
| 1 | `POST /stac/collections` |
| 2 | `PUT /stac/collections/{collection_id}` |
| 3 | `PATCH /stac/collections/{collection_id}` |
| 4 | `DELETE /stac/collections/{collection_id}` |
| 5 | `POST /stac/collections/{collection_id}/items` |
| 6 | `PUT /stac/collections/{collection_id}/items/{item_id}` |
| 7 | `PATCH /stac/collections/{collection_id}/items/{item_id}` |
| 8 | `DELETE /stac/collections/{collection_id}/items/{item_id}` |
| 9 | `POST /stac/collections/{collection_id}/bulk_items` |

  - Path parameters expand only to a scratch collection `tb-scratch` and item `tb-scratch-item`. These are re-seeded through the database before each config, so a write that gets through can never touch the seeded collections, `testbed-writes` included.
  - Write bodies create only `tb-scratch*` ids.

| Row | Request | C0 | C1 | C2 | C3 | Needs |
|---|---|---|---|---|---|---|
| A-1 | GET five routes on `websecure` (18143) | 200 ×5 A [p] | 401 ×5 G [p] | 200 ×5; `/stac` via P [s] | 401 ×5 G [f] | – |
| A-1r | GET five routes on `web` (18101) | 301 ×5, `Location` starts `https://eoapi.localtest.me/` [f] | same | same | same | – |
| A-1p | On `web` (18101): the A-2 write, and HEAD `/stac/collections` | 308 each, database unchanged [f] | same | same | same | – |
| A-2 | Write | 201 A [f] | 401 G [p] | 401 P [s] | 401 G [f] | – |
| A-3 | Each write op | recorded, no expectation | 401 G each [p] | 401 P each; never 2xx [s] | 401 G each [f] | – |
| A-4 | OPTIONS `/stac/collections` and `/raster/healthz`, `Origin: https://client.example.org`, `Access-Control-Request-Method: POST`, no token | 2xx, no data in body [f] | 401 G [p] | 2xx, no data in body [s/f] | 401 G [f] | – |

## Writes (KC)

Same write request as A-2.

| Row | Token | C0 | C1 | C2 | C3 |
|---|---|---|---|---|---|
| W-1 | K-bob | n/a | **201 A: the red** [f] | 403 P, `WWW-Authenticate` names `eoapi:write` [s] | 403 P [s] |
| W-2 | K-alice (no scope) | n/a | 201 A [f] | 403 P [s] | 403 P [s] |
| W-3 | K-bob-w, branch a | n/a | 201 A | 403 P [s] | 403 P [s] |
| W-3 | K-bob-w, branch b (scope issued without the role, mapping present) | n/a | 201 A | 201 A | 201 A |
| W-4 | K-alice-w, then DELETE of the same item with K-alice-w | n/a | 201 then 2xx | 201 then 2xx [s] | 201 then 2xx [f] |
| W-5 | K-otheraud (second client with the audience mapper) | n/a | 201 A [f] | 403 P [s] | 403 P [s] |
| W-6 | K-bob on each write op (committed list) | n/a | recorded | 403 P each [s] | 403 P each [s] |
| W-7 | K-bob, A-2 write on path variants (below), sent with `--path-as-is` | n/a | recorded | never 2xx, database unchanged; layer recorded [s/f] | never 2xx, database unchanged; layer recorded [s/f] |

W-7 path variants of `/stac/collections/testbed-writes/items`: trailing slash (`…/items/`), case change (`…/Items`), double slash (`/stac/collections//testbed-writes/items`), encoded slash (`/stac/collections/testbed-writes%2Fitems`), dot segments (`/stac/collections/x/../testbed-writes/items`), `;` suffix (`…/items;x`).

- The K-bob-w claim assertion picks the W-3 branch before any request, and only after probe K-map passed.
- Branch b is reported as a finding (stop rule), then the run continues.

## Reads (KC)

| Row | Token, request | C0 | C1 | C2 | C3 |
|---|---|---|---|---|---|
| R-1 | K-alice, five routes; `collections` lists `public-demo` and `confidential-demo` | 200 ×5 | 200 ×5 [p] | 200 ×5 [s] | 200 ×5 [f] |
| R-2 | K-carol, `/stac/collections` and `/raster/healthz` | n/a | 401 G ×2 [p] | 200, 200 [s] | 401 G ×2 [f] |
| R-3 | K-dave, `/stac/collections` | n/a | 403 G [f] | 200 [s] | 403 G [f] |
| R-4 | K-other (`aud == other-api`), `/stac/collections` and `/raster/healthz` | n/a | 403 G ×2 [p] | 401 P; 200 (raster ungated) [s] | 403 G ×2 [f] |
| R-5 | K-id, `/stac/collections` | n/a | 403 G [p] | 401 P [s] | 403 G [f] |
| R-6 | K-otheraud (second client with the audience mapper), `/stac/collections` | n/a | 200 [f] | 200 [s] | 200 [f] |
| R-7 | K-alice sent as `Basic base64(<jwt>:)`, `/stac/collections`, on 18143 | 200 A [f] | 403 G [p] | 401 P [s] | 403 G [f] |
| R-7r | Same on 18101 | 301 | 301 | 301 | 301 [f] |
| R-8 | K-noaud (no `aud`), `/stac/collections` | n/a | 403 G [f] | 401 P [s] | 403 G [f] |
| R-9 | K-path (`groups` in path form), `/stac/collections` | n/a | 401 G (as R-2) [f] | 200 [s] | 401 G [f] |

## Audience unset (variant `no-aud`, KC)

I-2 first confirms that `ALLOWED_JWT_AUDIENCES` is absent from the live proxy Deployment.

| Row | Request | C2 | C3 |
|---|---|---|---|
| M-1 | K-alice: GET `/stac/collections`, GET `/stac/search`; K-alice-w: write | 401 P ×3 [s] | 401 P ×3 [s] |
| M-2 | Anonymous GET `/stac/collections` | 200 (no token, nothing decoded) [s] | 401 G [f] |
| M-3 | K-alice: `/raster/healthz`, `/vector/collections` | 200 ×2 | 200 ×2 |

C0 and C1: n/a.

## Extra probes

| Row | Request | C0 | C1 | C2 | C3 | Needs |
|---|---|---|---|---|---|---|
| X-1 | `Authorization` reaches the layer behind the gate unchanged. K-alice GET `/tb-echo/` (testbed Ingress, same annotation, nginx returns `$http_authorization`): 200 and sha256(body) equals sha256 of the sent header. Also W-4 on C3 | n/a | 200, equal [f] | n/a | 200, equal [f] | KC |
| X-2 | Links on the 443 path. From the kind node: `curl -k --resolve eoapi.localtest.me:443:127.0.0.1`, token on stdin, anonymous on C0/C2 and K-alice on C1/C3. Paths: `/stac/`, `/stac/collections`, `/stac/collections/public-demo/items`, `/stac/search?collections=public-demo`, `/raster/collections/public-demo/WebMercatorQuad/tilejson.json?assets=data`, `/vector/collections`. (a) Every absolute href starts with `https://eoapi.localtest.me/`. (b) Every STAC href has exactly one `/stac` prefix (starts with `/stac/`, never `/stac/stac`, never bare `/collections`). (c) Each distinct STAC href (at most 50) is fetched with the same token: 200 | 0 off-origin; (b), (c) hold [f] | 0 off-origin [p]; (b), (c) hold [f] | same [f] | same [f] | KC (C1, C3) |
| X-3 | Fail closed. The page's block: oauth2-proxy scaled to 0 and the pod deleted, then K-alice GET `/stac/collections`, waiting up to 35 s. Restore runs in a `finally` block | n/a | 500 [p] | n/a | 500 [f] | KC |
| X-3 | Same, after restore (oauth2-proxy ready replica back to 1) | n/a | 200 within 5 s | n/a | 200 within 5 s | KC |
| X-4 | NetworkPolicy. A pod in ns `probe` first resolves each Service name (must resolve), then calls the stac, raster, vector Services and the database Service `eoapi-db-rw` (5432), plus the proxy Service on C3, with `--connect-timeout 5` | n/a | curl exit 28 (connect timeout) each [p] | n/a | exit 28 each, including the proxy [f] | – |
| X-4 | Positive control: the same image in ns `eoapi` (allowed by `allow-traefik-same-ns-cnpg`) calls the STAC Service at `/_mgmt/ping` | n/a | 200 | n/a | 200 | – |
| X-4 | Same `probe` pod via Traefik's `websecure` Service port (443, `-k`) | n/a | 401 G | n/a | 401 G | – |
| X-5 | CloudNativePG under the NetworkPolicy: at the end of the suite, at least 300 s after the policy was applied, annotate Cluster `eoapi-db` (forces a reconcile) and wait 30 s. Then: phase `Cluster in healthy state`, condition Ready True, and 0 operator log lines `Failed to extract instance status` in those 30 s | n/a | yes [f] | n/a | yes [f] | – |
| N-1 | Red for X-5, run by hand once before the first scored X-5: the page's policy without the `cnpg-system` rule, at least 300 s. Record the Cluster's status, conditions and phase and the operator's log lines about the instance. The signal that differs from the green becomes X-5's operator check, through a dated entry here, before X-5 is scored | n/a | recorded 2026-12-15 (below) | n/a | – | – |
| H-1 | HSTS: anonymous GET `/stac/collections` on 18143 carries `Strict-Transport-Security: max-age=31536000; includeSubDomains` | 200 A with it | 401 G with it [f] | 200 with it | 401 G with it [f] | – |

## Entrypoint gate (variant `ep`, C1 and C3)

Every row above keeps its expected cell. Plus:

| Row | Request | C1 `ep` | C3 `ep` |
|---|---|---|---|
| E-1 | Ingress `tb-open` (class traefik, host `eoapi.localtest.me`, path `/tb-open`, backend `tb-echo`, **no** middlewares annotation): anonymous GET on 18143 | 401 G [f] | 401 G [f] |
| E-2 | Same with K-alice | 200 [f] | 200 [f] |
| E-3 | Same anonymous GET on 18101 | 301 [f] | 301 [f] |
| E-4 | oauth2-proxy `/oauth2/auth` log lines for one K-alice GET `/stac/collections` | 2 (entrypoint + annotation; inferred from Traefik's middleware aggregation) [f] | 2 [f] |

## Forged tokens on C3 against Keycloak (KC)

Each forged token takes the exact payload of the K-alice-w token accepted just before (W-4, same mint) and changes only header and signature. Any foreign key is generated in memory per run.

| Row | Token |
|---|---|
| F-1 | `alg: none` |
| F-2 | `alg: None` |
| F-3 | HS256 keyed with Keycloak's published RSA public key |
| F-4 | RS256 with a foreign key and Keycloak's `kid` |
| F-5 | Foreign key in an embedded `jwk` header |

Each token is sent on GET `/stac/collections` and on the A-2 write, inside a K-alice bracket. Expected per config:

| C0 | C1 | C2 | C3 |
|---|---|---|---|
| n/a | 403 G [p, for another IdP] | 401 P [s] | 403 G [f] |

## Change log

- 2026-12-02: initial table.
- 2026-12-02 (red-team review, before any run):
  - Renamed the audience, scope and role to `eoapi-api`, `eoapi:write` and `eoapi-writer`; W-5 and R-6 now read "second client with the audience mapper".
  - Claims table: exact `aud`, `scope`, `typ`; `sub` and `email` presence; K-other now `aud == other-api`; added K-noaud and K-path; probes K-api-pw, K-api-cc, K-map.
  - Added the layer rules (proxy marker, body markers, write effects), I-3, the expected live state for I-2, render controls RC-1 to RC-4, the committed write-op list, A-1s, W-7, R-8, R-9, the 18143 half of R-7, and the X-2 (b)/(c), X-3 restore and X-4 control changes.
  - Forged tokens now copy the accepted K-alice-w payload.
  - The `no-aud` brackets use `/raster/healthz` on C3 and the per-request checks on C2 (see `DESIGN.md`, "Token handling").
- 2026-12-03 09:20 UTC, S1 freeze (written after the first scored runs; no expected cell changes). The values the table calls "frozen in S1" were fixed in a working note before the first scored run, from `helm template` renders of all four configs and the page, and never entered here. These are the values the suite asserts:
  - Chart Ingresses (release `eoapi`, ns `eoapi`): `eoapi-ingress` (`/stac`, `/raster`, `/vector`, `/`) and `eoapi-browser-ingress` (`/browser`). The I-2 inventory is these two, plus `tb-echo` in C1 and C3.
  - Backend of `/stac` on `eoapi-ingress`: Service `eoapi-stac` in C0 and C1, `eoapi-stac-auth-proxy` in C2 and C3.
  - The page's annotation value: `eoapi-auth@kubernetescrd,eoapi-edge@kubernetescrd`. In C1 and C3 each chart Ingress carries it exactly or followed by `,` and the chart's own middleware (`eoapi-eoapi-strip-prefix-middleware@kubernetescrd` on `eoapi-ingress`); `tb-echo` carries it exactly. "Absent" in C0 and C2 means the annotation is missing or does not contain `eoapi-auth@kubernetescrd` (the chart's own strip-prefix value stays).
  - `/raster/healthz` marker: a JSON object whose key set is exactly `{database_online, versions}`.
  - `/browser/` marker: HTML (not JSON) containing both `id="stac-browser-base"` and `STAC Browser`. First frozen as `id="stac-browser"`, which STAC Browser 5.2.1 does not render; amended after a C0 run failed both `/browser/` rows on the marker only (that run is kept). Neither string occurs in the doc server's page.
  - `/` marker: HTML (not JSON) containing `<title>eoAPI</title>` (chart template `services/doc-server.yaml`).
  - `/stac/collections` and `/vector/collections` markers: as in the legend.
- 2026-12-03 09:20 UTC, proxy marker and P cells (before the runs that use it). Old rule: "In C2 and C3, every `/stac` response that reached the proxy must carry it: P cells, and A cells on `/stac`." New rule: the legend's "Proxy marker" and "Proxy refusal shape" bullets. The C2 `/stac` cell of A-4 now asserts what it states (2xx, no data in the body) and no layer. Expected statuses are unchanged. Evidence:
  - Source, stac-auth-proxy 1.4.0 as installed in the pinned image (`versions.md`), `src/stac_auth_proxy/app.py`: `AddProcessTimeHeaderMiddleware` is added at line 162, `EnforceAuthMiddleware` at line 166 and `CORSMiddleware` at line 222. Starlette runs the middleware added last outermost, so auth refusals and preflight answers leave before the timing middleware (`middleware/AddProcessTimeHeaderMiddleware.py` lines 21-26, `name="proxy"`) runs. `middleware/EnforceAuthMiddleware.py` lines 110-113 answer every refusal as `JSONResponse({"detail": e.detail}, status_code=…, headers=e.headers)`; lines 134-199 set `WWW-Authenticate: Bearer` on each 401 and `Bearer scope="…"` on the 403.
  - Live, C2: anonymous `POST /stac/collections/testbed-writes/items` answered `401`, `Content-Type: application/json`, body `{"detail": "Not authenticated"}`, `Www-Authenticate: Bearer`, no `Server-Timing`; the `/stac/collections` preflight answered `200` with the proxy's CORS headers and no `Server-Timing`; the anonymous `GET /stac/collections` answered `200` with `Server-Timing: upstream…, proxy…`. Live, C3: the same write is refused by the gate with `401`, `Content-Type: text/plain; charset=utf-8`, a 13-byte body and no `WWW-Authenticate`.
  - Effect under the old rule: every P cell and the C2 `/stac` preflight failed on the marker alone, with the expected status (38 rows on C2, 13 on C3, 3 per `no-aud` variant), on two clusters.
  - Sensitivity: the new P check was run against a gate refusal on C3 (the suite told it ran C2, row A-2: expected `401 P`, observed `401 G`) and failed on the layer alone.
- 2026-12-15, rebase onto eoapi-k8s `develop` (before any run on it). The setup changed, so these cells changed with it:
  - Traefik now installs with the page's `docs/traefik-values.yaml` (chart 42.4.1), which redirects all of `web` to HTTPS (Traefik v3.7.19 `redirect.go`: 301 for GET, 308 for every other method). Plain HTTP can no longer reach the gate, so:
    - A-1 moves to 18143 with the same cells, and the old A-1s (18143, gated configs only) folds into it.
    - New A-1r and A-1p test the redirect on 18101, in every config.
    - R-7 is now 18143 only; the 18101 half becomes R-7r: 301, because the redirect router answers before `refuse-basic`.
    - Every other row already used the default port, which is now 18143. Their cells are unchanged.
    - X-4 "via Traefik" moves to the `websecure` Service port, because port 80 now only redirects.
  - The database is CloudNativePG (`postgresql.type: cloudnativepg`), not PGO:
    - The page's policy is renamed `allow-traefik-same-ns-cnpg`; it admits `cnpg-system` on 8000 and 5432 instead of the `pgo` namespace.
    - The X-4 negative list calls `eoapi-db-rw` instead of `eoapi-pgbouncer`.
    - I-2 checks that the Cluster is Ready, and X-5 checks it again after at least 300 s under the policy. The operator polls each instance's status on 8000, so a policy that blocks it would show there.
  - New I-2 item on Traefik's args, and new H-1, because the page now relies on upstream's HSTS list.
  - New variant `ep` and rows E-1 to E-4, for the page's entrypoint-gate block (never run before).
- 2026-12-15, after review `wf_c48f275a-34a` (before any run on develop):
  - The page now sets `ingress.entrypoints: websecure` in step 3, so `values/ep.yaml` is gone, and I-2 checks the annotation in C1 and C3.
  - The `ep` inventory includes `tb-open`. Without it, I-2 stopped every `ep` run.
  - R-7r now also runs on C0, and the stale line "R-7 on C0 and C2 runs on 18101 only" is gone.
  - X-3 waits 35 s and expects 500. Earlier runs mostly showed 000 because the suite stopped at 10 s, before Traefik's 30 s ForwardAuth timeout answered 500 (26 of 28 runs in `tb-proof`). The page now gives the same check.
  - X-5 could pass with the operator blocked. The new N-1 red fixes the operator signal before X-5 is scored.
  - The I-2 redirect check now accepts only the exact `to=:443`, and E-4 counts log lines from a fixed `--since-time`.
- 2026-12-15 11:40 UTC, N-1 run on C1, develop (before any scored X-5):
  - Evidence is in `~/DevDS/stac-auth-proxy-beyond-stac_2026-12-01/runs-2026-12-15-develop/` (`n1-red.log`, `n1-restore.log`).
  - Green, under the page's policy: phase `Cluster in healthy state`, Ready True, and 0 warnings.
  - Red, without the `cnpg-system` rule, after an annotation forced a reconcile: within 2 s the phase was `Instance Status Extraction Error: HTTP communication issue` and Ready went False. After 330 s the operator had logged `Failed to extract instance status from ready instances` 30 times.
  - With the page's policy restored and a forced reconcile: healthy phase and Ready True within 30 s, and 0 warnings.
  - This matches CloudNativePG 1.30.2 `internal/controller/cluster_controller.go:519-532`.
  - X-5's check is fixed accordingly (above). It forces the reconcile itself, because the operator reconciles only on events.
- 2026-12-15 12:05 UTC, E-4 measurement fix (the expected cell, 2, is unchanged):
  - The first ep runs (`C3-ep-20261215T115555Z`, `C1-ep-20261215T115925Z`) failed E-4 with 5.
  - The raw oauth2-proxy log with `--timestamps` shows the cause. Each request through the annotated route makes a pair of auth calls about 1 ms apart, and E-4's own request was exactly one pair. The extra lines came from earlier requests inside the window, which `kubectl logs --since-time` rounds down to whole seconds: E-1 and E-2 in the scored runs (5). In a `--only E` run, which also counted the precheck's requests, the result was 17.
  - E-4 now counts lines after the last auth line logged before its request, by the container's timestamps.
  - Sensitivity, same code: 1 call for `/tb-open/` (entrypoint gate only) and 2 for `/stac/collections`.
