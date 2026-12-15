# Testbed: Private API with ForwardAuth

A local kind cluster that checks `docs/private-api.md` end to end: Traefik ForwardAuth and oauth2-proxy in front of every eoAPI route, with a real OIDC provider (Keycloak) and, in some configs, STAC Auth Proxy on `/stac`. All names, users and data are synthetic.

This folder is evidence for the `docs/private-api.md` pull request and a way to re-run the page; it is not proposed for upstream eoapi-k8s.

Design: `DESIGN.md`. Expected results, fixed before any run: `expected-codes.md`. Pins: `versions.md`.

## Requirements

Docker (about 6 CPUs and 8 GB free), kind v0.32, kubectl, Helm 4, Python 3.11+ with PyJWT, `cryptography` and PyYAML, `openssl`, `curl`. On Apple silicon, STAC Browser runs under amd64 emulation.

## Use

```sh
./testbed up --config C1        # create the cluster (first run about 5 min), or upgrade it in place
./testbed suite                 # precheck, then every row for the running config; writes .work/runs/<config>-<time>.md (--out DIR elsewhere)
./testbed up --config C3        # switch config in place
./testbed up --config C3 --variant no-aud
./testbed up --config C3 --variant ep   # also gate the websecure entrypoint (the page's hardening block)
./testbed smoke                 # precheck only
./testbed down                  # delete the cluster
```

| Config | What runs |
|---|---|
| C0 | Chart defaults plus testbed base values (transactions on) |
| C1 | The page's gate only |
| C2 | STAC Auth Proxy on `/stac` only |
| C3 | Gate plus STAC Auth Proxy |

`--variant no-aud` (C2, C3) leaves the proxy's audience check unset.
`--variant ep` (C1, C3) adds the page's websecure middleware list to Traefik, `ingress.entrypoints: websecure`, and an unannotated Ingress `tb-open`.

Traefik is installed with the page's `docs/traefik-values.yaml` (chart 42.4.1), so port 18101 only redirects to HTTPS: the suite sends every gate check to 18143 and uses 18101 for redirect rows only.

The gate files (`values/oauth2-proxy.yaml`, `values/gate.yaml`, `manifests/gate.yaml`, `manifests/netpol.yaml`) are generated from the page's code blocks by `scripts/page-sync`, with a fixed substitution list. `up` and `suite` run `page-sync --check` and stop if they differ. Point it at the page with `TB_PAGE=path/to/private-api.md`.

`scripts/render-check` runs `helm template` checks (RC-1 to RC-4) without a cluster.

## Isolation

- One cluster, `authspike-tb1`. Its kubeconfig lives outside the repo: every command starts with `export KUBECONFIG=<task folder>/kube/authspike-tb1.yaml;`, and the scripts stop if it is unset or named otherwise. Every kubectl and helm call passes the literal context `kind-authspike-tb1` and checks the context and API server first. `~/.kube/config` is never read or written.
- Host ports, all on 127.0.0.1: 18101 (Traefik web), 18143 (websecure), 18160 (API server), 18180 (Keycloak).
- Passwords are generated at `up` into `.work/secrets.env` (mode 600). Tokens stay in memory; reports show claims and sha256 prefixes only.
- `.work/` is gitignored. `up` stops if it is not.
- `./testbed` runs docker, kind, kubectl and helm directly, so in a sandboxed shell it must run unsandboxed.

## Data

Seeded through the database, never through a gated path: the chart samples, `public-demo` and `confidential-demo` (one item each, asset `/data/tb.tif`, a 256×256 synthetic gradient COG), table `public.spike_points`, an empty `testbed-writes`, and `tb-scratch`, which is reset before each config and after any write that changed it.
