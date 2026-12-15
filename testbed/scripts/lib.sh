# Sourced by the testbed scripts. Paths, names and the kubectl/helm guards.
# shellcheck shell=bash
TB="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
W="$TB/.work"
CLUSTER="authspike-tb1"
CTX="kind-authspike-tb1"
# The kubeconfig lives outside the repo, in a task folder: export KUBECONFIG=<task folder>/kube/authspike-tb1.yaml first.
KCFG="${KUBECONFIG:-}"
case "$KCFG" in
  "$(cd "$TB/.." && pwd)"/*) echo "STOP: KUBECONFIG must be outside the repository (got '${KCFG}')" >&2; exit 1 ;;
  */kube/authspike-tb1.yaml) ;;
  *) echo "STOP: export KUBECONFIG=<task folder>/kube/authspike-tb1.yaml first (got '${KCFG}')" >&2; exit 1 ;;
esac
API_SERVER="https://127.0.0.1:18160"
ISSUER="http://keycloak.localtest.me:18180/realms/eoapi-test"
KC_IMAGE="quay.io/keycloak/keycloak:26.8.2-2@sha256:c68e286cacd87b942ac1939a0a1481461109d6acd3a57dc496969a319a76bbf0"
CURL_IMAGE="curlimages/curl:8.17.0@sha256:935d9100e9ba842cdb060de42472c7ca90cfe9a7c96e4dacb55e79e560b3ff40"
export HELM_CACHE_HOME="$W/helm/cache" HELM_CONFIG_HOME="$W/helm/config" HELM_DATA_HOME="$W/helm/data"

die() { echo "STOP: $*" >&2; exit 1; }

assert_ctx() {
  [ -f "$KCFG" ] || die "no kubeconfig at $KCFG"
  local c s
  c=$(command kubectl config current-context 2>/dev/null)
  [ "$c" = "$CTX" ] || die "context is '$c', not $CTX"
  s=$(command kubectl config view --minify -o jsonpath='{.clusters[0].cluster.server}')
  [ "$s" = "$API_SERVER" ] || die "API server is '$s', not $API_SERVER"
}
kc() { assert_ctx && command kubectl --context kind-authspike-tb1 "$@"; }
hm() { assert_ctx && command helm --kube-context kind-authspike-tb1 "$@"; }

# Host-side HTTP: pinned to 127.0.0.1, never through a proxy.
hcurl() { command curl -sS --noproxy '*' --resolve "keycloak.localtest.me:18180:127.0.0.1" --resolve "eoapi.localtest.me:18101:127.0.0.1" --resolve "eoapi.localtest.me:18143:127.0.0.1" "$@"; }

ports_free() {
  local p
  for p in 18101 18143 18160 18180; do
    if lsof -nP -iTCP:"$p" -sTCP:LISTEN >/dev/null 2>&1; then die "host port $p is in use"; fi
  done
}

# Passwords live in .work/secrets.env (mode 600), generated once.
gen_secrets() {
  mkdir -p "$W"
  [ -f "$W/secrets.env" ] && return 0
  umask 077
  {
    for u in ALICE BOB CAROL DAVE; do echo "TB_PW_$u=$(openssl rand -hex 16)"; done
    echo "KC_BOOTSTRAP_ADMIN_USERNAME=tb-admin"
    echo "KC_BOOTSTRAP_ADMIN_PASSWORD=$(openssl rand -hex 16)"
  } > "$W/secrets.env"
  chmod 600 "$W/secrets.env"
}
