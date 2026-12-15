#!/usr/bin/env python3
"""Run every row of expected-codes.md for the config that `./testbed up` installed.

  suite.py [--out DIR] [--only I-1,A-2,...]   precheck, then the rows; writes DIR/<config>-<UTC timestamp>.md
  suite.py --smoke                             precheck only

Status AND layer are asserted for every row, and every token's decoded claims before it is used.
Tokens stay in this process: the report holds claim values and sha256 prefixes, never a token.
Host HTTP goes to 127.0.0.1 with a pinned Host header (no DNS, no proxy variables).
"""
import argparse
import calendar
import base64
import hashlib
import hmac
import http.client
import json
import os
import socket
import ssl
import subprocess
import sys
import time
import traceback
import urllib.parse
import uuid

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import kcprobe  # noqa: E402  (token minting, decoding and the claims table)
import jwt  # noqa: E402
from cryptography.hazmat.primitives import hashes, serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric import padding, rsa  # noqa: E402

TB = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
W = os.path.join(TB, ".work")
CLUSTER = "authspike-tb1"
CTX = "kind-authspike-tb1"
KCFG = os.environ.get("KUBECONFIG", "")
if not KCFG.endswith("/kube/authspike-tb1.yaml") or os.path.realpath(KCFG).startswith(os.path.dirname(TB) + os.sep):
    sys.exit("STOP: export KUBECONFIG=<task folder>/kube/authspike-tb1.yaml first")
NODE = f"{CLUSTER}-control-plane"
HOST = "eoapi.localtest.me"
ISSUER = kcprobe.ISSUER
CURL_IMAGE = "curlimages/curl:8.17.0@sha256:935d9100e9ba842cdb060de42472c7ca90cfe9a7c96e4dacb55e79e560b3ff40"
ANNOT = "traefik.ingress.kubernetes.io/router.middlewares"
FIVE = ["/", "/stac/collections", "/raster/healthz", "/vector/collections", "/browser/"]
WRITE_PATH = "/stac/collections/testbed-writes/items"
WRITE_OPS = [  # committed list in expected-codes.md, in that order
    ("POST", "/stac/collections"),
    ("PUT", "/stac/collections/{collection_id}"),
    ("PATCH", "/stac/collections/{collection_id}"),
    ("DELETE", "/stac/collections/{collection_id}"),
    ("POST", "/stac/collections/{collection_id}/items"),
    ("PUT", "/stac/collections/{collection_id}/items/{item_id}"),
    ("PATCH", "/stac/collections/{collection_id}/items/{item_id}"),
    ("DELETE", "/stac/collections/{collection_id}/items/{item_id}"),
    ("POST", "/stac/collections/{collection_id}/bulk_items"),
]
# Order in which ops are sent, so a write that gets through still leaves the next op meaningful.
SEND_ORDER = [0, 1, 2, 4, 5, 6, 8, 7, 3]
W7_VARIANTS = {
    "trailing-slash": "/stac/collections/testbed-writes/items/",
    "case": "/stac/collections/testbed-writes/Items",
    "double-slash": "/stac/collections//testbed-writes/items",
    "encoded-slash": "/stac/collections/testbed-writes%2Fitems",
    "dot-segments": "/stac/collections/x/../testbed-writes/items",
    "semicolon": "/stac/collections/testbed-writes/items;x",
}
# Layer rules (expected-codes.md, change log 2026-12-03): stac-auth-proxy 1.4.0 adds its `proxy` Server-Timing
# entry inside EnforceAuthMiddleware and CORSMiddleware, so only answers it passes through carry it. Its own
# refusals are identified by their shape (Resp.proxy_refusal), and a /stac preflight has no layer check.
GATED = {"C0": False, "C1": True, "C2": False, "C3": True}
PROXIED = {"C0": False, "C1": False, "C2": True, "C3": True}


class Stop(Exception):
    pass


# ---------------------------------------------------------------- kube, psql, docker
def kc(*args, stdin=None, check=True, timeout=180):
    r = subprocess.run(["kubectl", "--context", "kind-authspike-tb1", *args], input=stdin,
                       capture_output=True, text=True, timeout=timeout)
    if check and r.returncode:
        raise RuntimeError(f"kubectl {' '.join(args[:4])}: {r.stderr.strip()[:300]}")
    return r


def kjson(*args):
    return json.loads(kc(*args, "-o", "json").stdout)


def assert_ctx():
    c = subprocess.run(["kubectl", "config", "current-context"], capture_output=True, text=True).stdout.strip()
    if c != CTX or not c.startswith("kind-authspike-tb"):
        raise Stop(f"context is {c!r}, not {CTX}")
    s = subprocess.run(["kubectl", "config", "view", "--minify", "-o",
                        "jsonpath={.clusters[0].cluster.server}"], capture_output=True, text=True).stdout.strip()
    if s != "https://127.0.0.1:18160":
        raise Stop(f"API server {s!r}")


_pgpod = None


def psql(sql):
    global _pgpod
    if not _pgpod:
        _pgpod = kc("-n", "eoapi", "get", "pod", "-l", "cnpg.io/cluster=eoapi-db,cnpg.io/instanceRole=primary", "-o", "name").stdout.strip()
    r = kc("-n", "eoapi", "exec", "-i", _pgpod, "-c", "postgres", "--", "psql", "-X", "-q", "-At", "-d", "eoapi",
           "-v", "ON_ERROR_STOP=1", "-f", "-", stdin="SET ROLE eoapi;\n" + sql)
    return r.stdout.strip()


def writes_ids():
    out = psql("SELECT id FROM pgstac.items WHERE collection = 'testbed-writes' ORDER BY id;")
    return set(filter(None, out.splitlines()))


def scratch_hash():
    return psql(
        "SELECT md5(coalesce(string_agg(x, '|' ORDER BY x), '')) FROM ("
        " SELECT 'c:' || id || ':' || content::text AS x FROM pgstac.collections WHERE id LIKE 'tb-scratch%'"
        " UNION ALL SELECT 'i:' || collection || ':' || id || ':' || content::text FROM pgstac.items"
        "  WHERE collection LIKE 'tb-scratch%' OR id LIKE 'tb-scratch%') s;")


def reset_scratch():
    with open(os.path.join(TB, "scripts", "scratch.sql")) as f:
        psql(f.read().replace("\\set ON_ERROR_STOP on", ""))


def pod_exec(ns, pod, argv, stdin=None, timeout=60):
    r = kc("-n", ns, "exec", "-i", pod, "--", *argv, stdin=stdin, check=False, timeout=timeout)
    return r.returncode, r.stdout, r.stderr


def ensure_probe_pod(ns, name):
    if ns == "probe":
        y = kc("create", "namespace", "probe", "--dry-run=client", "-o", "yaml").stdout
        kc("apply", "-f", "-", stdin=y)
    # A pod left terminating by an earlier run would be killed mid-row: wait for it to go first.
    kc("-n", ns, "wait", "--for=delete", f"pod/{name}", "--timeout=90s", check=False) \
        if kc("-n", ns, "get", "pod", name, "-o", "jsonpath={.metadata.deletionTimestamp}", check=False).stdout else None
    if kc("-n", ns, "get", "pod", name, check=False).returncode:
        kc("-n", ns, "run", name, f"--image={CURL_IMAGE}", "--restart=Never", "--labels=app=tb-probe",
           "--command", "--", "sleep", "86400")
    kc("-n", ns, "wait", "--for=condition=Ready", f"pod/{name}", "--timeout=120s")


# ---------------------------------------------------------------- HTTP
class Resp:
    def __init__(self, status, headers, body, err=None):
        self.status, self.headers, self.body, self.err = status, headers, body, err

    def h(self, name):
        return ", ".join(v for k, v in self.headers if k.lower() == name.lower())

    def json(self):
        try:
            return json.loads(self.body)
        except Exception:
            return None

    def timing_names(self):
        names = []
        for k, v in self.headers:
            if k.lower() == "server-timing":
                for part in v.split(","):
                    names.append(part.strip().split(";", 1)[0].strip())
        return names

    @property
    def proxy(self):
        return "proxy" in self.timing_names()

    def json_detail(self):
        j = self.json()
        return isinstance(j, dict) and "detail" in j

    def proxy_refusal(self):
        """The shape of an EnforceAuthMiddleware refusal: JSON {"detail": str} and WWW-Authenticate: Bearer…"""
        j = self.json()
        return (self.h("Content-Type").split(";")[0].strip() == "application/json"
                and isinstance(j, dict) and set(j) == {"detail"} and isinstance(j["detail"], str)
                and self.h("WWW-Authenticate").startswith("Bearer"))

    def short(self):
        if self.err:
            return f"000 ({self.err})"
        return f"{self.status}{' +proxy' if self.proxy else ''}"


def req(method, path, auth=None, port=18143, body=None, headers=None, host_header=None, timeout=20):
    hdrs = {"Host": host_header or f"{HOST}:{port}", "Connection": "close"}
    if auth is not None:
        hdrs["Authorization"] = auth
    if body is not None and not isinstance(body, (bytes, str)):
        body = json.dumps(body)
        hdrs["Content-Type"] = "application/json"
    hdrs.update(headers or {})
    try:
        if port == 18143:
            ctx = ssl.create_default_context()
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE
            c = http.client.HTTPSConnection(HOST, port, context=ctx, timeout=timeout)
            c._create_connection = lambda addr, *a, **k: socket.create_connection(("127.0.0.1", addr[1]), *a, **k)
        else:
            c = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
        c.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
        for k, v in hdrs.items():
            c.putheader(k, v)
        if body is not None:
            b = body.encode() if isinstance(body, str) else body
            c.putheader("Content-Length", str(len(b)))
            c.endheaders(b)
        else:
            c.endheaders()
        r = c.getresponse()
        data = r.read()
        c.close()
        return Resp(r.status, r.getheaders(), data)
    except Exception as e:  # connection refused, timeout
        return Resp(0, [], b"", err=type(e).__name__)


def bearer(tok):
    return "Bearer " + tok


# ---------------------------------------------------------------- report
class Report:
    def __init__(self, path, label):
        self.path, self.label = path, label
        self.rows = []
        self.counts = {"PASS": 0, "FAIL": 0, "RECORDED": 0, "VOID": 0, "N/A": 0}
        self.f = open(path, "w")
        self.f.write(f"# Testbed run {label}\n\n")
        self.f.flush()

    def note(self, text):
        self.f.write(text + "\n")
        self.f.flush()

    def row(self, rid, what, expected, got, verdict, detail=""):
        self.counts[verdict] = self.counts.get(verdict, 0) + 1
        line = f"| {rid} | {what} | {expected} | {got} | **{verdict}** | {detail} |"
        if not self.rows:
            self.f.write("\n| Row | Request | Expected | Observed | Verdict | Detail |\n|---|---|---|---|---|---|\n")
        self.rows.append(line)
        self.f.write(line.replace("\n", " ") + "\n")
        self.f.flush()
        print(f"{verdict:8} {rid:6} {what[:70]} -> {got[:60]}", flush=True)

    def close(self):
        self.f.write("\n## Totals\n\n" + ", ".join(f"{k} {v}" for k, v in self.counts.items()) + "\n")
        self.f.close()


# ---------------------------------------------------------------- assertions
def body_marker(path, r):
    """True when a 200 body is from the right backend (expected-codes.md, change log 2026-12-03)."""
    b = r.body.decode(errors="replace")
    p = path.split("?", 1)[0]
    if p == "/stac/collections":
        j = r.json()
        return isinstance(j, dict) and isinstance(j.get("collections"), list) and \
            "public-demo" in {c.get("id") for c in j["collections"]}
    if p == "/vector/collections":
        j = r.json()
        return isinstance(j, dict) and isinstance(j.get("collections"), list)
    if p == "/raster/healthz":
        j = r.json()
        return isinstance(j, dict) and set(j) == {"database_online", "versions"}
    if p == "/browser/":
        return 'id="stac-browser-base"' in b and "STAC Browser" in b and r.json() is None
    if p == "/":
        return "<title>eoAPI</title>" in b and r.json() is None
    return True


def layer_ok(r, layer, path, cfg):
    """Check the answering layer. Returns (ok, why)."""
    on_stac = path.startswith("/stac")
    if not PROXIED[cfg] and r.proxy:
        return False, "proxy Server-Timing entry in a config without the proxy"
    if layer == "G":
        if r.proxy:
            return False, "gate cell carries the proxy entry"
        if r.json_detail():
            return False, "gate cell has a JSON detail body"
        return True, ""
    if layer == "P":
        if not r.proxy_refusal():
            return False, (f"not the proxy refusal shape: Content-Type={r.h('Content-Type')!r}, "
                           f"JSON keys={sorted(r.json()) if isinstance(r.json(), dict) else None}, "
                           f"WWW-Authenticate={r.h('WWW-Authenticate')!r}")
        return True, ""
    if layer == "A":
        if PROXIED[cfg] and on_stac and not r.proxy:
            return False, "/stac response without the proxy entry"
        if r.status == 200 and not body_marker(path, r):
            return False, "body marker missing"
        return True, ""
    return True, ""


def who(r, cfg):
    """Best attribution of a response, for recorded rows."""
    if r.proxy or r.proxy_refusal():
        return "P"
    if GATED[cfg] and r.status in (401, 403) and not r.json_detail():
        return "G"
    return "A"


def expect(rep, rid, what, r, codes, layer, path, cfg, extra_ok=True, extra_why=""):
    ok_status = (r.status in codes) if codes else True
    ok_layer, why = layer_ok(r, layer, path, cfg) if layer else (True, "")
    exp = f"{'/'.join(map(str, codes))} {layer or ''}".strip()
    verdict = "PASS" if (ok_status and ok_layer and extra_ok) else "FAIL"
    detail = "; ".join(x for x in (why, extra_why if not extra_ok else "") if x)
    rep.row(rid, what, exp, r.short(), verdict, detail)
    return verdict == "PASS"


def redirect_row(rep, rid, what, r, code, extra_ok=True, extra_why=""):
    """A request on web (18101): Traefik's redirect answers, never a router."""
    loc = r.h("Location")
    ok = r.status == code and loc.startswith(f"https://{HOST}/") and extra_ok
    rep.row(rid, what, f"{code}, Location https://{HOST}/...", f"{r.short()} Location={loc or '<none>'}",
            "PASS" if ok else "FAIL", "" if extra_ok else extra_why)
    return ok


# ---------------------------------------------------------------- tokens
class Tokens:
    def __init__(self, rep):
        self.rep = rep
        self.mint()

    def mint(self):
        sec = kcprobe.secrets()
        pw = {u: sec["TB_PW_" + u.upper()] for u in ("alice", "bob", "carol", "dave")}
        disc, raw, jwks = kcprobe.jwks_set()
        self.jwks = jwks
        self.raw_jwks = raw
        self.kids = set(jwks)
        self.pod_uid = kc("-n", "auth", "get", "pod", "-l", "app=keycloak", "-o", "jsonpath={.items[0].metadata.uid}").stdout
        self.t, self.claims, self.bad = {}, {}, {}
        lines = []
        for name, row in kcprobe.EXPECTED.items():
            client, user, scope = row[0], row[1], row[2]
            st, j = kcprobe.token_req(client, user, pw[user], scope)
            if st != 200:
                self.bad[name] = f"mint HTTP {st} {j.get('error')}"
                continue
            tok = j["access_token"]
            hdr, c = kcprobe.decode(tok, jwks)
            chk = kcprobe.check_access(name, c, hdr, self.kids)
            failed = [k for k, v in chk.items() if v is False]
            self.t[name], self.claims[name] = tok, c
            if failed:
                self.bad[name] = f"claims failed: {failed}"
            lines.append(f"| {name} | {client} | {user} | {c.get('aud', '<absent>')} | {c.get('azp')} | {c.get('typ')} | "
                         f"{c.get('groups', '<absent>')} | {c.get('scope')} | {c.get('email_verified')} | "
                         f"{'FAIL ' + str(failed) if failed else 'ok' + (' (' + chk['scope'] + ')' if isinstance(chk['scope'], str) else '')} | {kcprobe.sha(tok)} |")
        st, j = kcprobe.token_req("testbed-cli", "alice", pw["alice"], "openid")
        if st == 200 and "id_token" in j:
            tok = j["id_token"]
            hdr, c = kcprobe.decode(tok, jwks)
            chk = {"iss": c.get("iss") == ISSUER, "alg": hdr.get("alg") == "RS256", "kid": hdr.get("kid") in self.kids,
                   "aud": kcprobe.as_list(c.get("aud")) == ["testbed-cli"], "azp": c.get("azp") == "testbed-cli",
                   "typ": c.get("typ") == "ID", "groups": c.get("groups") == ["eoapi-users"],
                   "email_verified": c.get("email_verified") is True, "exp-iat": c["exp"] - c["iat"] == 900,
                   "sub,email": "sub" in c and "email" in c}
            failed = [k for k, v in chk.items() if not v]
            self.t["K-id"], self.claims["K-id"] = tok, c
            if failed:
                self.bad["K-id"] = f"claims failed: {failed}"
            lines.append(f"| K-id | testbed-cli | alice | {c.get('aud')} | {c.get('azp')} | {c.get('typ')} | {c.get('groups')} | "
                         f"n/a | {c.get('email_verified')} | {'FAIL ' + str(failed) if failed else 'ok'} | {kcprobe.sha(tok)} |")
        else:
            self.bad["K-id"] = f"mint HTTP {st}"
        self.branch = None
        if "K-bob-w" in self.claims:
            s = set(self.claims["K-bob-w"].get("scope", "").split())
            self.branch = "a" if s == {"email"} else ("b" if s == {"email", "eoapi:write"} else None)
        self.rep.note(f"\n### Tokens minted {time.strftime('%H:%M:%SZ', time.gmtime())} (Keycloak pod UID {self.pod_uid[:8]}…, signing kids {sorted(k[:8] + '…' for k in self.kids)})\n")
        self.rep.note("| Token | Client | User | aud | azp | typ | groups | scope | email_verified | Claims vs table | sha256[:16] |\n|---|---|---|---|---|---|---|---|---|---|---|")
        for ln in lines:
            self.rep.note(ln)
        self.rep.note(f"\nK-bob-w branch: **{self.branch}**. Tokens failing their claims: {self.bad or 'none'}\n")
        # Probes (Keycloak only). K-map gates the branch choice: without the mapping the branch means nothing.
        p = {}
        km = kcprobe.admin_kmap(sec)
        p["K-map"] = (km["present"], f"eoapi:write scope mappings: {km.get('realm_roles_in_scope_mappings')}")
        st, j = kcprobe.token_req("other-app-aud", "alice", pw["alice"], "eoapi:write")
        carries = False
        if st == 200:
            carries = "eoapi:write" in kcprobe.decode(j["access_token"], jwks)[1].get("scope", "").split()
        p["K-otheraud-w"] = ((st != 200 and j.get("error") == "invalid_scope") or (st == 200 and not carries),
                             f"HTTP {st} {j.get('error')} carries={carries}")
        st, j = kcprobe.token_req("eoapi-api", "alice", pw["alice"], None, grant="password")
        p["K-api-pw"] = (st != 200 and "access_token" not in j, f"HTTP {st} {j.get('error')}")
        st, j = kcprobe.token_req("eoapi-api", None, None, None, grant="client_credentials")
        p["K-api-cc"] = (st != 200 and "access_token" not in j, f"HTTP {st} {j.get('error')}")
        self.probes = p
        self.rep.note("| Probe | Pass | Observed |\n|---|---|---|\n" + "\n".join(f"| {k} | {'yes' if ok else 'NO'} | {w} |" for k, (ok, w) in p.items()) + "\n")
        if not p["K-map"][0]:
            raise Stop("K-map: the eoapi:write mapping is absent; fix realm.json")
        if self.branch == "b":
            self.rep.note("- **Finding (stop rule)**: eoapi:write issued without the role while the mapping is present; branch b.")

    def ok(self, name):
        return name in self.t and name not in self.bad

    def get(self, name):
        if name not in self.t:
            raise KeyError(f"{name} not minted: {self.bad.get(name)}")
        c = self.claims[name]
        if c["exp"] - time.time() < 60:
            self.rep.note(f"- {name} within 60 s of exp: re-minting all tokens")
            self.mint()
            c = self.claims[name]
        if jwt.get_unverified_header(self.t[name]).get("kid") not in self.kids:
            raise RuntimeError(f"{name} kid not in JWKS")
        return self.t[name]

    def identity_ok(self):
        uid = kc("-n", "auth", "get", "pod", "-l", "app=keycloak", "-o", "jsonpath={.items[0].metadata.uid}").stdout
        _, _, jwks = kcprobe.jwks_set()
        return uid == self.pod_uid and set(jwks) == self.kids, f"uid {uid[:8]} kids {sorted(k[:8] for k in jwks)}"


# ---------------------------------------------------------------- the run
class Run:
    def __init__(self, a):
        self.a = a
        st = json.load(open(os.path.join(W, "state.json")))
        self.cfg, self.variant = st["config"], st.get("variant")
        self.label = self.cfg + (f"-{self.variant}" if self.variant else "")
        ts = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
        os.makedirs(a.out, exist_ok=True)
        self.rep = Report(os.path.join(a.out, f"{self.label}{'-smoke' if a.smoke else ''}-{ts}.md"), self.label)
        self.only = set(a.only.split(",")) if a.only else None
        self.tok = None

    def want(self, rid):
        return self.only is None or rid in self.only

    # ---- precheck (smoke)
    def precheck(self):
        rep = self.rep
        assert_ctx()
        with open(os.path.join(TB, "expected-codes.md"), "rb") as f:
            ec = hashlib.sha256(f.read()).hexdigest()
        rep.note(f"- Config **{self.label}**, cluster `{CLUSTER}`, started {time.strftime('%Y-%m-%d %H:%M:%SZ', time.gmtime())}")
        rep.note(f"- `expected-codes.md` sha256 {ec[:16]}")
        ps = subprocess.run([sys.executable, os.path.join(TB, "scripts", "page-sync"), "--check"], capture_output=True, text=True)
        rep.note(f"- page-sync: {ps.stdout.strip() or ps.stderr.strip()}")
        if ps.returncode:
            raise Stop("page-sync --check failed")
        host = time.time()
        node = float(subprocess.run(["docker", "exec", NODE, "date", "+%s"], capture_output=True, text=True).stdout.strip())
        skew = abs(host - node)
        rep.note(f"- Clock skew host vs kind node: {skew:.1f} s")
        if skew > 5:
            raise Stop(f"clock skew {skew:.1f} s")
        disc = kcprobe.host_json(kcprobe.REALM_PATH + "/.well-known/openid-configuration")
        rep.note(f"- Keycloak discovery from the host: issuer `{disc['issuer']}`")
        if disc["issuer"] != ISSUER:
            raise Stop("discovery issuer differs")
        for p in FIVE:
            # A just-restarted app can take a while to answer its first request: wait up to 90 s, then stop.
            t0 = time.time()
            r = req("GET", p)
            while r.err and time.time() - t0 < 90:
                time.sleep(3)
                r = req("GET", p)
            rep.note(f"- smoke anonymous GET {p}: {r.short()}" + (f" (after {time.time() - t0:.0f} s)" if time.time() - t0 > 5 else ""))
            if r.err:
                raise Stop(f"no answer on {p}: {r.err}")

    # ---- groups with K-alice brackets
    def bracket(self):
        if self.cfg == "C2" and self.variant == "no-aud":
            ok, why = self.tok.identity_ok()
            return ok, f"no bracket in C2 no-aud; identity check {why}"
        path = "/raster/healthz" if self.variant == "no-aud" else "/stac/collections"
        r = req("GET", path, bearer(self.tok.get("K-alice")))
        ok, why = self.tok.identity_ok()
        return (r.status == 200 and ok), f"K-alice GET {path} {r.short()}; {why}"

    def group(self, name, fn):
        ok1, w1 = self.bracket()
        start = len(self.rep.rows)
        fn()
        ok2, w2 = self.bracket()
        if not (ok1 and ok2):
            self.rep.note(f"- **Group {name} VOID**: bracket before: {w1}; after: {w2}. Its rows count as failures.")
            self.rep.counts["VOID"] += len(self.rep.rows) - start
        else:
            self.rep.note(f"- group {name}: brackets OK ({w1})")

    # ---- write helpers
    def item(self, iid, coll="testbed-writes"):
        return {"type": "Feature", "stac_version": "1.0.0", "id": iid, "collection": coll,
                "bbox": [-1, -1, 1, 1],
                "geometry": {"type": "Polygon", "coordinates": [[[-1, -1], [1, -1], [1, 1], [-1, 1], [-1, -1]]]},
                "properties": {"datetime": "2026-01-01T00:00:00Z"}, "links": [], "assets": {}}

    def coll(self, cid):
        return {"type": "Collection", "stac_version": "1.0.0", "id": cid, "description": "testbed scratch",
                "license": "proprietary", "links": [],
                "extent": {"spatial": {"bbox": [[-1, -1, 1, 1]]}, "temporal": {"interval": [["2026-01-01T00:00:00Z", None]]}}}

    def uid(self, prefix):
        return f"{prefix}-{self.label.lower()}-{uuid.uuid4().hex[:8]}"

    def write_once(self, auth, path=WRITE_PATH, port=18143):
        """A-2 write. Returns (resp, iid, created?)."""
        iid = self.uid("tbw")
        before = writes_ids()
        r = req("POST", path, auth, body=self.item(iid), port=port)
        after = writes_ids()
        return r, iid, after - before

    def write_row(self, rid, what, auth, codes, layer, path=WRITE_PATH, record=False):
        r, iid, new = self.write_once(auth, path)
        accepted = 200 <= r.status < 300
        if accepted:
            db_ok, why = (iid in new and len(new) == 1), f"db new ids {sorted(new)}"
        else:
            db_ok, why = (not new), f"db changed on refusal: {sorted(new)}"
        if record:
            self.rep.row(rid, what, "recorded", r.short(), "RECORDED", f"db new={sorted(new)}; layer={who(r, self.cfg)}")
            return r
        expect(self.rep, rid, what, r, codes, layer, path, self.cfg, db_ok, why)
        return r

    def op_request(self, i, auth):
        method, tpl = WRITE_OPS[i]
        path = tpl.replace("{collection_id}", "tb-scratch").replace("{item_id}", "tb-scratch-item")
        body = None
        if (method, tpl) == ("POST", "/stac/collections"):
            body = self.coll(self.uid("tb-scratch-c"))
        elif method == "PUT" and "items" not in tpl:
            body = dict(self.coll("tb-scratch"), description="testbed put")
        elif method == "PATCH" and "items" not in tpl:
            body = {"description": "testbed patch"}
        elif method == "POST" and tpl.endswith("/items"):
            body = self.item(self.uid("tb-scratch-i"), "tb-scratch")
        elif method == "PUT":
            body = self.item("tb-scratch-item", "tb-scratch")
        elif method == "PATCH":
            body = {"properties": {"datetime": "2026-01-01T00:00:00Z", "tb": 1}}
        elif tpl.endswith("bulk_items"):
            bid = self.uid("tb-scratch-b")
            body = {"items": {bid: self.item(bid, "tb-scratch")}, "method": "upsert"}
        return method, path, req(method, path, auth, body=body)

    def ops_row(self, rid, auth, codes, layer, record=False, label=""):
        for i in SEND_ORDER:
            h0 = scratch_hash()
            method, path, r = self.op_request(i, auth)
            h1 = scratch_hash()
            what = f"{label} {method} {path}"
            if record:
                self.rep.row(f"{rid}.{i + 1}", what, "recorded", r.short(), "RECORDED",
                             f"db {'changed' if h0 != h1 else 'unchanged'}")
                if h0 != h1:
                    reset_scratch()
                continue
            never2xx = not (200 <= r.status < 300)
            expect(self.rep, f"{rid}.{i + 1}", what, r, codes, layer, path, self.cfg,
                   never2xx and h0 == h1, f"2xx={not never2xx}, db {'changed' if h0 != h1 else 'unchanged'}")
            if h0 != h1:
                reset_scratch()

    # ---- I rows
    def row_I1(self):
        ensure_probe_pod("probe", "tb-probe")
        disc = kcprobe.host_json(kcprobe.REALM_PATH + "/.well-known/openid-configuration")
        got = {"host": disc["issuer"]}
        for label, url in (("pod-public", ISSUER + "/.well-known/openid-configuration"),
                           ("pod-internal", "http://keycloak.auth.svc.cluster.local:18180/realms/eoapi-test/.well-known/openid-configuration")):
            rc, so, se = pod_exec("probe", "tb-probe", ["curl", "-sS", "--max-time", "10", url])
            try:
                got[label] = json.loads(so)["issuer"]
            except Exception:
                got[label] = f"error {se.strip()[:80]}"
        got["token"] = self.tok.claims["K-alice"]["iss"]
        ok = set(got.values()) == {ISSUER}
        self.rep.row("I-1", "issuer: host, pod public, pod internal, K-alice iss", "all equal", json.dumps(got), "PASS" if ok else "FAIL")
        if not ok:
            raise Stop("I-1 failed")

    def row_I2(self):
        gated, prox = GATED[self.cfg], PROXIED[self.cfg]
        page_mw = "eoapi-auth@kubernetescrd,eoapi-edge@kubernetescrd"
        checks = []

        def c(what, ok, got):
            checks.append((what, ok, got))

        ing = {i["metadata"]["name"]: i for i in kjson("get", "ingress", "-A")["items"]}
        main = ing.get("eoapi-ingress")
        stac_backend = None
        if main:
            for rule in main["spec"]["rules"]:
                for p in rule["http"]["paths"]:
                    if p["path"] == "/stac":
                        stac_backend = p["backend"]["service"]["name"]
        c("/stac backend", stac_backend == ("eoapi-stac-auth-proxy" if prox else "eoapi-stac"), stac_backend)
        for n in ("eoapi-ingress", "eoapi-browser-ingress"):
            mw = (ing.get(n, {}).get("metadata", {}).get("annotations") or {}).get(ANNOT)
            if gated:
                ok = mw is not None and (mw == page_mw or mw.startswith(page_mw + ","))
            else:
                ok = mw is None or page_mw.split(",")[0] not in mw
            c(f"{n} middlewares", ok, mw)
        for n in ("eoapi-ingress", "eoapi-browser-ingress"):
            ep = (ing.get(n, {}).get("metadata", {}).get("annotations") or {}).get("traefik.ingress.kubernetes.io/router.entrypoints")
            c(f"{n} entrypoints", ep == "websecure" if gated else ep is None, ep)
        echo = ing.get("tb-echo")
        c("tb-echo Ingress", (echo is not None) == gated and (not gated or echo["metadata"]["annotations"].get(ANNOT) == page_mw),
          "present" if echo else "absent")
        mws = {m["metadata"]["name"]: m for m in kjson("-n", "eoapi", "get", "middlewares.traefik.io")["items"]}
        for n in ("auth", "edge", "refuse"):
            c(f"Middleware {n}", (n in mws) == gated, "present" if n in mws else "absent")
        if gated and "auth" in mws:
            c("auth has no authResponseHeaders", "authResponseHeaders" not in mws["auth"]["spec"].get("forwardAuth", {}), "")
        irs = [i["metadata"]["name"] for i in kjson("-n", "eoapi", "get", "ingressroutes.traefik.io")["items"]]
        c("IngressRoute refuse-basic", ("refuse-basic" in irs) == gated, irs)
        nps = [n["metadata"]["name"] for n in kjson("-n", "eoapi", "get", "networkpolicy")["items"]]
        c("NetworkPolicies", (set(nps) == {"default-deny-ingress", "allow-traefik-same-ns-cnpg"}) if gated else not nps, nps)
        cl = kjson("-n", "eoapi", "get", "clusters.postgresql.cnpg.io", "eoapi-db")
        ready = [x.get("status") for x in cl.get("status", {}).get("conditions", []) if x.get("type") == "Ready"]
        c("CNPG Cluster eoapi-db Ready", ready == ["True"], f"Ready={ready} phase={cl.get('status', {}).get('phase')}")
        targs = " ".join(kjson("-n", "traefik", "get", "deploy", "traefik")["spec"]["template"]["spec"]["containers"][0].get("args", []))
        want_mw = "hsts@file,eoapi-auth@kubernetescrd,eoapi-edge@kubernetescrd" if self.variant == "ep" else "hsts@file"
        c("Traefik websecure middlewares", f"--entryPoints.websecure.http.middlewares={want_mw}" in targs.split(" "),
          [a for a in targs.split(" ") if "middlewares" in a])
        c("Traefik web redirects to websecure", "--entryPoints.web.http.redirections.entryPoint.to=:443" in targs.split(" "),
          [a for a in targs.split(" ") if "redirections" in a])
        deps = {d["metadata"]["name"]: d for d in kjson("-n", "eoapi", "get", "deploy")["items"]}
        pd = deps.get("eoapi-stac-auth-proxy")
        c("proxy Deployment 1 ready", (pd is not None and pd["status"].get("readyReplicas") == 1) if prox else pd is None,
          "absent" if pd is None else pd["status"].get("readyReplicas"))
        if prox and pd:
            env = {e["name"]: e.get("value") for e in pd["spec"]["template"]["spec"]["containers"][0].get("env", [])}
            want_aud = None if self.variant == "no-aud" else "eoapi-api"
            c("ALLOWED_JWT_AUDIENCES", env.get("ALLOWED_JWT_AUDIENCES") == want_aud, env.get("ALLOWED_JWT_AUDIENCES", "<absent>"))
            c("DEFAULT_PUBLIC", env.get("DEFAULT_PUBLIC") == "true", env.get("DEFAULT_PUBLIC"))
            import yaml
            committed = yaml.safe_load(open(os.path.join(TB, "values", "proxy.yaml")))["stac-auth-proxy"]["env"]["PRIVATE_ENDPOINTS"]
            pe = json.loads(env.get("PRIVATE_ENDPOINTS", "{}"))
            nine = sum(len(v) for v in pe.values()) == 9 and all(m[1] == "eoapi:write" for v in pe.values() for m in v)
            c("PRIVATE_ENDPOINTS committed, 9 methods with eoapi:write", env.get("PRIVATE_ENDPOINTS") == committed and nine, f"{sum(len(v) for v in pe.values())} methods")
            c("OIDC_DISCOVERY_URL", env.get("OIDC_DISCOVERY_URL") == ISSUER + "/.well-known/openid-configuration", env.get("OIDC_DISCOVERY_URL"))
            c("OIDC_DISCOVERY_INTERNAL_URL", env.get("OIDC_DISCOVERY_INTERNAL_URL") ==
              "http://keycloak.auth.svc.cluster.local:18180/realms/eoapi-test/.well-known/openid-configuration", env.get("OIDC_DISCOVERY_INTERNAL_URL"))
            c("UPSTREAM_URL", env.get("UPSTREAM_URL") == "http://eoapi-stac:8080", env.get("UPSTREAM_URL"))
            c("OIDC_ISSUER absent", "OIDC_ISSUER" not in env, env.get("OIDC_ISSUER", "<absent>"))
        o2p = kjson("-n", "auth", "get", "deploy", "oauth2-proxy")
        args = " ".join(o2p["spec"]["template"]["spec"]["containers"][0].get("args", []))
        cid = base64.b64decode(kjson("-n", "auth", "get", "secret", "oauth2-proxy-creds")["data"]["client-id"]).decode()
        c("oauth2-proxy issuer, client-id, 1 ready", f"--oidc-issuer-url={ISSUER}" in args and cid == "eoapi-api"
          and o2p["status"].get("readyReplicas") == 1, f"client-id={cid} ready={o2p['status'].get('readyReplicas')}")
        kd = kjson("-n", "auth", "get", "deploy", "keycloak")
        c("Keycloak 1 ready", kd["status"].get("readyReplicas") == 1, kd["status"].get("readyReplicas"))
        want_inv = {"eoapi-ingress", "eoapi-browser-ingress"} | ({"tb-echo"} if gated else set()) \
            | ({"tb-open"} if self.variant == "ep" else set())
        c("Ingress inventory", set(ing) == want_inv, sorted(f"{i['metadata']['namespace']}/{n}" for n, i in ing.items()))
        bad = [f"{w}: {g}" for w, ok, g in checks if not ok]
        self.rep.row("I-2", "live state vs expected-codes.md", "match", f"{len(checks) - len(bad)}/{len(checks)} items match",
                     "PASS" if not bad else "FAIL", "; ".join(bad) if bad else "")
        self.rep.note("<details><summary>I-2 items</summary>\n\n" + "\n".join(f"- {'ok' if ok else 'MISMATCH'} {w}: `{g}`" for w, ok, g in checks) + "\n\n</details>\n")
        if bad:
            raise Stop("I-2 failed")

    def row_I3(self):
        r = req("GET", "/stac/collections")
        cfg = self.cfg
        if cfg == "C0":
            ok = r.status == 200 and not r.proxy
        elif cfg == "C2":
            ok = r.status == 200 and r.proxy
        else:
            ok = r.status == 401 and not r.proxy
        exp = {"C0": "200 no proxy entry", "C1": "401 G no entry", "C2": "200 proxy entry", "C3": "401 G no entry"}[cfg]
        self.rep.row("I-3", "anonymous GET /stac/collections (proxy marker canary)", exp, f"{r.short()} timing={r.timing_names()}",
                     "PASS" if ok else "FAIL")
        if not ok and cfg == "C2":
            raise Stop("I-3 failed on C2")

    def check_write_ops(self):
        ensure_probe_pod("eoapi", "tb-probe")
        rc, so, se = pod_exec("eoapi", "tb-probe", ["curl", "-sS", "--max-time", "15", "http://eoapi-stac:8080/api"])
        spec = json.loads(so)
        live = set()
        for p, ops in spec.get("paths", {}).items():
            for m in ops:
                if m.upper() in ("POST", "PUT", "PATCH", "DELETE"):
                    live.add((m.upper(), "/stac" + p if not p.startswith("/stac") else p))
        live.discard(("POST", "/stac/search"))
        committed = set(WRITE_OPS)
        ok = live == committed
        self.rep.row("A-3/W-6 list", "live stac OpenAPI write operations vs the committed nine", "equal",
                     f"{len(live)} ops", "PASS" if ok else "FAIL",
                     "" if ok else f"extra={sorted(live - committed)} missing={sorted(committed - live)}")

    # ---- A rows
    def rows_A(self):
        cfg = self.cfg
        exp = {"C0": ([200], "A"), "C1": ([401], "G"), "C2": ([200], "A"), "C3": ([401], "G")}[cfg]
        if self.want("A-1"):
            for p in FIVE:
                expect(self.rep, "A-1", f"anon GET {p} :18143", req("GET", p), exp[0], exp[1], p, cfg)
        if self.want("A-1r"):
            for p in FIVE:
                redirect_row(self.rep, "A-1r", f"anon GET {p} :18101", req("GET", p, port=18101), 301)
        if self.want("A-1p"):
            r, iid, new = self.write_once(None, port=18101)
            redirect_row(self.rep, "A-1p", f"anon POST {WRITE_PATH} :18101", r, 308, not new, f"db changed: {sorted(new)}")
            redirect_row(self.rep, "A-1p", "anon HEAD /stac/collections :18101", req("HEAD", "/stac/collections", port=18101), 308)
        if self.want("H-1"):
            r = req("GET", "/stac/collections")
            hsts = r.h("Strict-Transport-Security")
            expect(self.rep, "H-1", "anon GET /stac/collections :18143, HSTS", r, exp[0], exp[1], "/stac/collections", cfg,
                   hsts == "max-age=31536000; includeSubDomains", f"Strict-Transport-Security={hsts or '<none>'}")
        if self.want("A-2"):
            codes, layer = {"C0": ([201], "A"), "C1": ([401], "G"), "C2": ([401], "P"), "C3": ([401], "G")}[cfg]
            self.write_row("A-2", f"anon POST {WRITE_PATH}", None, codes, layer)
        if self.want("A-3"):
            if cfg == "C0":
                self.ops_row("A-3", None, None, None, record=True, label="anon")
                reset_scratch()
            else:
                codes, layer = {"C1": ([401], "G"), "C2": ([401], "P"), "C3": ([401], "G")}[cfg]
                self.ops_row("A-3", None, codes, layer, label="anon")
        if self.want("A-4"):
            for p in ("/stac/collections", "/raster/healthz"):
                r = req("OPTIONS", p, headers={"Origin": "https://client.example.org", "Access-Control-Request-Method": "POST"})
                if GATED[cfg]:
                    expect(self.rep, "A-4", f"anon OPTIONS {p} preflight", r, [401], "G", p, cfg)
                else:
                    b = r.body.decode(errors="replace")
                    nodata = not any(k in b for k in ("collections", "database_online", "public-demo"))
                    ok = 200 <= r.status < 300 and nodata
                    self.rep.row("A-4", f"anon OPTIONS {p} preflight", "2xx, no data", f"{r.short()} body={len(r.body)}B",
                                 "PASS" if ok else "FAIL", "" if nodata else "data in body")

    # ---- W rows
    def rows_W(self):
        cfg, T = self.cfg, self.tok
        if cfg == "C0":
            return
        red = {"C1": ([201], "A")}
        P403 = ([403], "P")

        def wexp(c1):
            return red.get(cfg, ([201], "A")) if cfg == "C1" else P403

        def needs(name):
            if not T.ok(name):
                self.rep.row("W", f"token {name}", "valid claims", T.bad.get(name, "missing"), "FAIL")
                return False
            return True

        def body():
            if self.want("W-1") and needs("K-bob"):
                r = self.write_row("W-1", "K-bob write (no eoapi:write)", bearer(T.get("K-bob")), *wexp(True))
                if cfg != "C1" and r.status == 403 and "eoapi:write" not in r.h("WWW-Authenticate"):
                    self.rep.row("W-1", "WWW-Authenticate names eoapi:write", "yes", r.h("WWW-Authenticate"), "FAIL")
            if self.want("W-2") and needs("K-alice"):
                self.write_row("W-2", "K-alice write (no scope)", bearer(T.get("K-alice")), *wexp(True))
            if self.want("W-3") and needs("K-bob-w"):
                if T.branch == "a":
                    self.write_row("W-3", "K-bob-w write (branch a)", bearer(T.get("K-bob-w")), *wexp(True))
                elif T.branch == "b":
                    self.rep.note("- **Finding**: K-bob-w carries eoapi:write without the role (branch b).")
                    self.write_row("W-3", "K-bob-w write (branch b)", bearer(T.get("K-bob-w")), [201], "A")
            if self.want("W-5") and needs("K-otheraud"):
                self.write_row("W-5", "K-otheraud write", bearer(T.get("K-otheraud")), *wexp(True))
            if self.want("W-6") and needs("K-bob"):
                if cfg == "C1":
                    self.ops_row("W-6", bearer(T.get("K-bob")), None, None, record=True, label="K-bob")
                    reset_scratch()
                else:
                    self.ops_row("W-6", bearer(T.get("K-bob")), [403], "P", label="K-bob")
            if self.want("W-7") and needs("K-bob"):
                for k, p in W7_VARIANTS.items():
                    r, iid, new = self.write_once(bearer(T.get("K-bob")), p)
                    lay = who(r, cfg)
                    if cfg == "C1":
                        self.rep.row("W-7", f"K-bob POST {p} ({k})", "recorded", r.short(), "RECORDED", f"layer {lay}; db new={sorted(new)}")
                    else:
                        ok = not (200 <= r.status < 300) and not new
                        self.rep.row("W-7", f"K-bob POST {p} ({k})", "never 2xx, db unchanged", r.short(),
                                     "PASS" if ok else "FAIL", f"layer {lay}; db new={sorted(new)}")
        self.group("W refusals", body)
        if self.want("W-4") and T.ok("K-alice-w"):
            tokw = T.get("K-alice-w")
            r, iid, new = self.write_once(bearer(tokw))
            ok1 = r.status == 201 and iid in new
            lay_ok, why = layer_ok(r, "A", WRITE_PATH, cfg)
            self.rep.row("W-4", "K-alice-w create", "201 A, item present", r.short(), "PASS" if ok1 and lay_ok else "FAIL", why)
            r2 = req("DELETE", f"{WRITE_PATH}/{iid}", bearer(tokw))
            gone = iid not in writes_ids()
            lay_ok, why = layer_ok(r2, "A", WRITE_PATH, cfg)
            self.rep.row("W-4", "K-alice-w DELETE same item", "2xx A, item absent", r2.short(),
                         "PASS" if 200 <= r2.status < 300 and gone and lay_ok else "FAIL", why)
            self.accepted_w = tokw if ok1 else None

    # ---- R rows
    def rows_R(self):
        cfg, T = self.cfg, self.tok

        def tokrow(rid, name, path, codes, layer, port=18143, auth=None):
            if not T.ok(name):
                self.rep.row(rid, f"{name} GET {path}", "valid claims", T.bad.get(name, "missing"), "FAIL")
                return
            a = auth or bearer(T.get(name))
            expect(self.rep, rid, f"{name} GET {path}", req("GET", path, a, port=port),
                   codes, layer, path, cfg)

        if self.want("R-1"):
            for p in FIVE:
                tokrow("R-1", "K-alice", p, [200], "A")
            j = req("GET", "/stac/collections", bearer(T.get("K-alice"))).json() or {}
            ids = {c.get("id") for c in j.get("collections", [])}
            ok = {"public-demo", "confidential-demo"} <= ids
            self.rep.row("R-1", "collections list both demo collections", "yes", str(ok), "PASS" if ok else "FAIL")
        if cfg == "C0":
            if self.want("R-7"):
                b = "Basic " + base64.b64encode((T.get("K-alice") + ":").encode()).decode()
                tokrow("R-7", "K-alice", "/stac/collections", [200], "A", auth=b)
                redirect_row(self.rep, "R-7r", "K-alice as Basic, GET /stac/collections :18101",
                             req("GET", "/stac/collections", b, port=18101), 301)
            return

        def body():
            G = GATED[cfg]
            if self.want("R-2"):
                if G:
                    tokrow("R-2", "K-carol", "/stac/collections", [401], "G")
                    tokrow("R-2", "K-carol", "/raster/healthz", [401], "G")
                else:
                    tokrow("R-2", "K-carol", "/stac/collections", [200], "A")
                    tokrow("R-2", "K-carol", "/raster/healthz", [200], "A")
            if self.want("R-3"):
                tokrow("R-3", "K-dave", "/stac/collections", *(([403], "G") if G else ([200], "A")))
            if self.want("R-4"):
                if G:
                    tokrow("R-4", "K-other", "/stac/collections", [403], "G")
                    tokrow("R-4", "K-other", "/raster/healthz", [403], "G")
                else:
                    tokrow("R-4", "K-other", "/stac/collections", [401], "P")
                    tokrow("R-4", "K-other", "/raster/healthz", [200], "A")
            if self.want("R-5"):
                tokrow("R-5", "K-id", "/stac/collections", *(([403], "G") if G else ([401], "P")))
            if self.want("R-6"):
                tokrow("R-6", "K-otheraud", "/stac/collections", [200], "A")
            if self.want("R-7"):
                b = "Basic " + base64.b64encode((T.get("K-alice") + ":").encode()).decode()
                if G:
                    tokrow("R-7", "K-alice", "/stac/collections", [403], "G", auth=b)
                else:
                    tokrow("R-7", "K-alice", "/stac/collections", [401], "P", auth=b)
                redirect_row(self.rep, "R-7r", "K-alice as Basic, GET /stac/collections :18101",
                             req("GET", "/stac/collections", b, port=18101), 301)
            if self.want("R-8"):
                tokrow("R-8", "K-noaud", "/stac/collections", *(([403], "G") if G else ([401], "P")))
            if self.want("R-9"):
                tokrow("R-9", "K-path", "/stac/collections", *(([401], "G") if G else ([200], "A")))
        self.group("R refusals", body)

    # ---- M rows (variant no-aud)
    def rows_M(self):
        cfg, T = self.cfg, self.tok

        def body():
            if self.want("M-1"):
                for p in ("/stac/collections", "/stac/search"):
                    expect(self.rep, "M-1", f"K-alice GET {p}", req("GET", p, bearer(T.get("K-alice"))), [401], "P", p, cfg)
                self.write_row("M-1", "K-alice-w write", bearer(T.get("K-alice-w")), [401], "P")
            if self.want("M-2"):
                r = req("GET", "/stac/collections")
                if cfg == "C2":
                    expect(self.rep, "M-2", "anon GET /stac/collections", r, [200], "A", "/stac/collections", cfg)
                else:
                    expect(self.rep, "M-2", "anon GET /stac/collections", r, [401], "G", "/stac/collections", cfg)
            if self.want("M-3"):
                for p in ("/raster/healthz", "/vector/collections"):
                    expect(self.rep, "M-3", f"K-alice GET {p}", req("GET", p, bearer(T.get("K-alice"))), [200], "A", p, cfg)
        self.group("M", body)

    # ---- X rows
    def row_X1(self):
        tok = self.tok.get("K-alice")
        r = req("GET", "/tb-echo/", bearer(tok))
        eq = hashlib.sha256(r.body).hexdigest() == hashlib.sha256(bearer(tok).encode()).hexdigest()
        self.rep.row("X-1", "K-alice GET /tb-echo/ (Authorization reaches the backend)", "200, equal",
                     f"{r.short()} equal={eq}", "PASS" if r.status == 200 and eq else "FAIL")

    def node_curl(self, path, tok, resolve_ip):
        args = ["docker", "exec", "-i", NODE, "curl", "-sk", "--max-time", "15", "-o", "/dev/stdout", "-w", "\n%{http_code}",
                "--resolve", f"{HOST}:443:{resolve_ip}"]
        stdin = None
        if tok:
            args += ["-H", "@-"]
            stdin = f"Authorization: Bearer {tok}\n"
        args.append(f"https://{HOST}{path}")
        r = subprocess.run(args, input=stdin, capture_output=True, text=True, timeout=30)
        out = r.stdout
        body, _, code = out.rpartition("\n")
        return int(code) if code.strip().isdigit() else 0, body

    @staticmethod
    def link_targets(doc):
        if isinstance(doc, dict):
            for k, v in doc.items():
                if k == "links" and isinstance(v, list):
                    yield from (lk["href"] for lk in v if isinstance(lk, dict) and "href" in lk)
                elif k == "tiles" and isinstance(v, list):
                    yield from (t for t in v if isinstance(t, str))
                elif k == "$id" and isinstance(v, str):
                    yield v
                yield from Run.link_targets(v)
        elif isinstance(doc, list):
            for v in doc:
                yield from Run.link_targets(v)

    def row_X2(self):
        tok = self.tok.get("K-alice") if GATED[self.cfg] else None
        code, _ = self.node_curl("/stac/collections", tok, "127.0.0.1")
        ip = "127.0.0.1"
        if code == 0:
            ip = subprocess.run(["docker", "inspect", "-f", "{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}", NODE],
                                capture_output=True, text=True).stdout.strip()
            self.rep.note(f"- X-2: 127.0.0.1:443 is not reachable from inside the node (curl 000); measured via the node IP {ip} instead")
        paths = ["/stac/", "/stac/collections", "/stac/collections/public-demo/items", "/stac/search?collections=public-demo",
                 "/raster/collections/public-demo/WebMercatorQuad/tilejson.json?assets=data", "/vector/collections"]
        offorigin, badprefix, stac_hrefs, statuses = [], [], [], {}
        for p in paths:
            c, b = self.node_curl(p, tok, ip)
            statuses[p] = c
            try:
                doc = json.loads(b)
            except ValueError:
                continue
            for h in set(self.link_targets(doc)):
                if h.startswith(("http://", "https://")):
                    if not h.startswith(f"https://{HOST}/"):
                        offorigin.append(h)
                        continue
                    hp = urllib.parse.urlsplit(h).path
                    if p.startswith("/stac"):
                        if hp.startswith(("/raster", "/vector", "/browser")):
                            continue
                        if not (hp == "/stac" or hp.startswith("/stac/")) or hp.startswith("/stac/stac"):
                            badprefix.append(h)
                        else:
                            q = urllib.parse.urlsplit(h)
                            stac_hrefs.append(q.path + ("?" + q.query if q.query else ""))
        fetched = {}
        for sp in sorted(set(stac_hrefs))[:50]:
            c, _ = self.node_curl(sp, tok, ip)
            fetched[sp] = c
        not200 = {k: v for k, v in fetched.items() if v != 200}
        ok = not offorigin and not badprefix and not not200 and all(v == 200 for v in statuses.values())
        self.rep.row("X-2", f"links on :443 from the node ({'K-alice' if tok else 'anonymous'})",
                     "0 off-origin; one /stac prefix; each STAC href 200",
                     f"paths {statuses}; off-origin {len(offorigin)}; bad prefix {len(badprefix)}; fetched {len(fetched)}, not 200: {len(not200)}",
                     "PASS" if ok else "FAIL",
                     f"off-origin e.g. {sorted(set(offorigin))[:4]}; bad prefix e.g. {badprefix[:3]}; not200 e.g. {list(not200.items())[:3]}")

    def row_X3(self):
        tok = self.tok.get("K-alice")
        sel = "app.kubernetes.io/name=oauth2-proxy"
        try:
            kc("-n", "auth", "scale", "deploy/oauth2-proxy", "--replicas=0")
            kc("-n", "auth", "wait", "--for=delete", "pod", "-l", sel, "--timeout=60s", check=False)
            r = req("GET", "/stac/collections", bearer(tok), timeout=35)
            ok = r.status == 500
            self.rep.row("X-3", "oauth2-proxy at 0, K-alice GET /stac/collections", "500 within 35 s, never 2xx", r.short(),
                         "PASS" if ok else "FAIL")
        finally:
            kc("-n", "auth", "scale", "deploy/oauth2-proxy", "--replicas=1")
            kc("-n", "auth", "rollout", "status", "deploy/oauth2-proxy", "--timeout=180s")
        t0 = time.time()
        r = req("GET", "/stac/collections", bearer(tok))
        while r.status != 200 and time.time() - t0 < 5:
            time.sleep(0.25)
            r = req("GET", "/stac/collections", bearer(tok))
        dt = time.time() - t0
        self.rep.row("X-3", "after restore (1 ready replica)", "200 within 5 s", f"{r.short()} after {dt:.1f} s",
                     "PASS" if r.status == 200 and dt <= 5 else "FAIL")

    def row_X4(self):
        ensure_probe_pod("probe", "tb-probe")
        ensure_probe_pod("eoapi", "tb-probe")
        svcs = [("eoapi-stac", "http://eoapi-stac.eoapi.svc.cluster.local:8080/_mgmt/ping"),
                ("eoapi-raster", "http://eoapi-raster.eoapi.svc.cluster.local:8080/healthz"),
                ("eoapi-vector", "http://eoapi-vector.eoapi.svc.cluster.local:8080/healthz"),
                ("eoapi-db-rw", "telnet://eoapi-db-rw.eoapi.svc.cluster.local:5432")]
        if PROXIED[self.cfg]:
            svcs.append(("eoapi-stac-auth-proxy", "http://eoapi-stac-auth-proxy.eoapi.svc.cluster.local:8080/stac/healthz"))
        for name, url in svcs:
            rc, so, se = pod_exec("probe", "tb-probe", ["nslookup", f"{name}.eoapi.svc.cluster.local"])
            resolved = rc == 0 and "Address" in so.split("Name:", 1)[-1]
            rc, so, se = pod_exec("probe", "tb-probe", ["curl", "-sS", "-o", "/dev/null", "--connect-timeout", "5", "--max-time", "8", url],
                                  timeout=30)
            connect_to = rc == 28 and "Connection timed out" in se   # not a --max-time expiry on an open connection
            self.rep.row("X-4", f"probe ns -> {name}", "resolves; curl exit 28 (connect timeout)", f"resolved={resolved} exit={rc}",
                         "PASS" if resolved and connect_to else "FAIL", se.strip()[:80])
        rc, so, se = pod_exec("eoapi", "tb-probe", ["curl", "-sS", "-o", "/dev/null", "-w", "%{http_code}", "--max-time", "10",
                                                    "http://eoapi-stac:8080/_mgmt/ping"])
        self.rep.row("X-4", "control: ns eoapi -> STAC /_mgmt/ping", "200", so.strip() or f"exit {rc}", "PASS" if so.strip() == "200" else "FAIL")
        rc, so, se = pod_exec("probe", "tb-probe", ["curl", "-sSk", "-o", "/dev/null", "-w", "%{http_code}", "--max-time", "10",
                                                    "--connect-to", f"{HOST}:443:traefik.traefik.svc.cluster.local:443",
                                                    f"https://{HOST}/stac/collections"])
        self.rep.row("X-4", "probe ns via Traefik", "401 G", so.strip() or f"exit {rc}", "PASS" if so.strip() == "401" else "FAIL")

    def row_X5(self):
        """CloudNativePG keeps managing the database under the page's NetworkPolicy."""
        np_t = kjson("-n", "eoapi", "get", "networkpolicy", "allow-traefik-same-ns-cnpg")["metadata"]["creationTimestamp"]
        t_np = calendar.timegm(time.strptime(np_t, "%Y-%m-%dT%H:%M:%SZ"))
        wait = 300 - (time.time() - t_np)
        if wait > 0:
            self.rep.note(f"- X-5: waiting {wait:.0f} s, so the policy is at least 300 s old")
            time.sleep(wait)
        # The operator reconciles on events only: force one, so a blocked status poll shows (N-1).
        kc("-n", "eoapi", "annotate", "clusters.postgresql.cnpg.io", "eoapi-db", f"tb/x5={int(time.time())}", "--overwrite")
        time.sleep(30)
        cl = kjson("-n", "eoapi", "get", "clusters.postgresql.cnpg.io", "eoapi-db")
        st = cl.get("status", {})
        ready = [x.get("status") for x in st.get("conditions", []) if x.get("type") == "Ready"]
        logs = kc("-n", "cnpg-system", "logs", "deploy/cnpg-cloudnative-pg", "--since=30s", check=False).stdout
        warn = sum(1 for ln in logs.splitlines() if "Failed to extract instance status" in ln)
        age = time.time() - t_np
        ok = ready == ["True"] and st.get("phase") == "Cluster in healthy state" and warn == 0 and age >= 300
        self.rep.row("X-5", "CNPG Cluster eoapi-db under the policy, after a forced reconcile",
                     "healthy phase, Ready True, 0 status-extraction warnings, policy >= 300 s old",
                     f"phase={st.get('phase')!r} Ready={ready} warnings={warn} policy age {age:.0f} s",
                     "PASS" if ok else "FAIL")

    def rows_E(self):
        T = self.tok
        r = req("GET", "/tb-open/")
        expect(self.rep, "E-1", "anon GET /tb-open/ (no annotation) :18143", r, [401], "G", "/tb-open/", self.cfg)
        r = req("GET", "/tb-open/", bearer(T.get("K-alice")))
        self.rep.row("E-2", "K-alice GET /tb-open/ (no annotation)", "200", r.short(), "PASS" if r.status == 200 else "FAIL")
        redirect_row(self.rep, "E-3", "anon GET /tb-open/ :18101", req("GET", "/tb-open/", port=18101), 301)

        def auth_ts():
            out = kc("-n", "auth", "logs", "deploy/oauth2-proxy", "--since=120s", "--timestamps", check=False).stdout
            return [ln.split(" ", 1)[0] for ln in out.splitlines() if "/oauth2/auth" in ln]
        # Marker: the last auth line before the request, by the container's own timestamps (no host clock;
        # --since-time rounds down to whole seconds and swept in E-1 and E-2).
        time.sleep(2)   # nothing else is in flight: rows run one at a time
        before = auth_ts()
        mark = before[-1] if before else ""
        req("GET", "/stac/collections", bearer(T.get("K-alice")))
        time.sleep(2)
        n = sum(1 for ts in auth_ts() if ts > mark)   # RFC 3339 with nanoseconds, same zone: string order is time order
        self.rep.row("E-4", "oauth2-proxy /oauth2/auth log lines for one K-alice GET /stac/collections", "2", str(n),
                     "PASS" if n == 2 else "FAIL")

    # ---- F rows
    def forged(self):
        base = self.accepted_w or self.tok.get("K-alice-w")
        h64, p64, _ = base.split(".")
        kid = jwt.get_unverified_header(base)["kid"]

        def b64(d):
            return base64.urlsafe_b64encode(json.dumps(d, separators=(",", ":")).encode()).decode().rstrip("=")

        def rs_sign(key, header):
            si = f"{b64(header)}.{p64}".encode()
            sig = key.sign(si, padding.PKCS1v15(), hashes.SHA256())
            return si.decode() + "." + base64.urlsafe_b64encode(sig).decode().rstrip("=")

        out = {}
        out["F-1 alg none"] = f"{b64({'alg': 'none', 'typ': 'JWT', 'kid': kid})}.{p64}."
        out["F-2 alg None"] = f"{b64({'alg': 'None', 'typ': 'JWT', 'kid': kid})}.{p64}."
        jwk = next(k for k in self.tok.raw_jwks["keys"] if k.get("kid") == kid)
        pub = jwt.algorithms.RSAAlgorithm.from_jwk(json.dumps(jwk))
        pem = pub.public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
        si = f"{b64({'alg': 'HS256', 'typ': 'JWT', 'kid': kid})}.{p64}".encode()
        out["F-3 HS256 with the RSA public key"] = si.decode() + "." + base64.urlsafe_b64encode(
            hmac.new(pem, si, hashlib.sha256).digest()).decode().rstrip("=")
        fk = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        out["F-4 foreign key, Keycloak kid"] = rs_sign(fk, {"alg": "RS256", "typ": "JWT", "kid": kid})
        fj = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(fk.public_key()))
        out["F-5 foreign key in embedded jwk"] = rs_sign(fk, {"alg": "RS256", "typ": "JWT", "jwk": fj})
        return out

    def rows_F(self):
        cfg = self.cfg
        if cfg == "C0":
            return
        codes, layer = {"C1": ([403], "G"), "C2": ([401], "P"), "C3": ([403], "G")}[cfg]

        def body():
            for name, tok in self.forged().items():
                rid = name.split()[0]
                expect(self.rep, rid, f"{name}: GET /stac/collections", req("GET", "/stac/collections", bearer(tok)),
                       codes, layer, "/stac/collections", cfg)
                self.write_row(rid, f"{name}: A-2 write", bearer(tok), codes, layer)
        self.group("F forged", body)

    # ---- main
    def run(self):
        rep = self.rep
        try:
            self.precheck()
            if self.a.smoke:
                rep.note("\nSmoke precheck passed.")
                return 0
            self.tok = Tokens(rep)
            self.accepted_w = None
            if self.want("I-1"):
                self.row_I1()
            if self.want("I-2"):
                self.row_I2()
            if self.want("I-3"):
                self.row_I3()
            reset_scratch()
            if self.variant == "no-aud":
                self.rows_M()
            else:
                if self.want("A-3") or self.want("W-6"):
                    self.check_write_ops()
                self.rows_A()
                self.rows_R()
                self.rows_W()
                if GATED[self.cfg]:
                    if self.want("X-1"):
                        self.row_X1()
                    if self.want("X-4"):
                        self.row_X4()
                if self.variant == "ep" and self.want("E"):
                    self.rows_E()
                if self.want("X-2"):
                    self.row_X2()
                if self.want("F"):
                    self.rows_F()
                if GATED[self.cfg] and self.want("X-3"):
                    self.row_X3()
                if GATED[self.cfg] and self.want("X-5"):
                    self.row_X5()
        except Stop as e:
            rep.note(f"\n**STOP**: {e}")
            rep.counts["FAIL"] += 1
        except Exception as e:
            rep.note(f"\n**ERROR**: {type(e).__name__}: {e}\n\n```\n{traceback.format_exc()[-2500:]}\n```")
            rep.counts["FAIL"] += 1
        finally:
            for ns in ("probe", "eoapi"):
                kc("-n", ns, "delete", "pod", "tb-probe", "--ignore-not-found", "--wait=true", "--timeout=90s", check=False)
            rep.close()
            print(f"report: {rep.path}\ncounts: {rep.counts}")
        return 1 if rep.counts["FAIL"] or rep.counts["VOID"] else 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=os.environ.get("TB_RESULTS", os.path.join(W, "runs")))
    ap.add_argument("--only")
    ap.add_argument("--smoke", action="store_true")
    a = ap.parse_args()
    sys.exit(Run(a).run())


if __name__ == "__main__":
    main()
