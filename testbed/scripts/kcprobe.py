#!/usr/bin/env python3
"""Keycloak helpers for suite.py: token minting, decoding and the claims table.
Tokens stay in this process; output never holds a signature or a whole token.
Needs PyJWT with cryptography on the host. Host HTTP goes to 127.0.0.1 with a pinned Host header (no proxy, no DNS).
"""
import hashlib
import http.client
import json
import os
import urllib.parse

import jwt  # PyJWT
from jwt import PyJWKSet

ISSUER = "http://keycloak.localtest.me:18180/realms/eoapi-test"
HOSTPORT = ("127.0.0.1", 18180)
HOSTHDR = "keycloak.localtest.me:18180"
REALM_PATH = "/realms/eoapi-test"
WORK = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".work")


def sha(s):
    return hashlib.sha256(s.encode()).hexdigest()[:16]


def secrets():
    out = {}
    with open(os.path.join(WORK, "secrets.env")) as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith("#"):
                k, v = line.split("=", 1)
                out[k] = v
    return out


def host_req(method, path, body=None, headers=None):
    c = http.client.HTTPConnection(*HOSTPORT, timeout=20)
    h = {"Host": HOSTHDR}
    h.update(headers or {})
    if isinstance(body, dict):
        body = urllib.parse.urlencode(body)
        h["Content-Type"] = "application/x-www-form-urlencoded"
    c.request(method, path, body=body, headers=h)
    r = c.getresponse()
    data = r.read()
    c.close()
    return r.status, data


def host_json(path):
    st, data = host_req("GET", path)
    if st != 200:
        raise SystemExit(f"GET {path} -> {st}")
    return json.loads(data)


def path_of(url):
    u = urllib.parse.urlsplit(url)
    if u.netloc != HOSTHDR:
        raise SystemExit(f"unexpected host in {url}")
    return u.path + (("?" + u.query) if u.query else "")


def token_req(client, user=None, pw=None, scope=None, grant="password", secret=None):
    body = {"grant_type": grant, "client_id": client}
    if user:
        body.update(username=user, password=pw)
    if scope is not None:
        body["scope"] = scope
    if secret:
        body["client_secret"] = secret
    st, data = host_req("POST", REALM_PATH + "/protocol/openid-connect/token", body)
    try:
        j = json.loads(data)
    except ValueError:
        j = {"raw": data[:200].decode(errors="replace")}
    return st, j


def decode(tok, jwks):
    hdr = jwt.get_unverified_header(tok)
    key = jwks[hdr["kid"]].key
    claims = jwt.decode(tok, key, algorithms=["RS256"], issuer=ISSUER,
                        options={"verify_aud": False, "require": ["exp", "iat", "iss"]})
    return hdr, claims


def as_list(v):
    if v is None:
        return None
    return v if isinstance(v, list) else [v]


# The claims table of testbed/expected-codes.md, KC section. Bold cells are the point of each row.
EXPECTED = {
    #  name        client          user     scope           aud              azp              typ       groups              scope set                    ev
    "K-alice":   ("testbed-cli",   "alice", None,           ["eoapi-api"],   "testbed-cli",   "Bearer", ["eoapi-users"],    {"email"},                   True),
    "K-alice-w": ("testbed-cli",   "alice", "eoapi:write",  ["eoapi-api"],   "testbed-cli",   "Bearer", ["eoapi-users"],    {"email", "eoapi:write"},    True),
    "K-bob":     ("testbed-cli",   "bob",   None,           ["eoapi-api"],   "testbed-cli",   "Bearer", ["eoapi-users"],    {"email"},                   True),
    "K-bob-w":   ("testbed-cli",   "bob",   "eoapi:write",  ["eoapi-api"],   "testbed-cli",   "Bearer", ["eoapi-users"],    "BRANCH",                    True),
    "K-carol":   ("testbed-cli",   "carol", None,           ["eoapi-api"],   "testbed-cli",   "Bearer", "ABSENT_OR_EMPTY",  {"email"},                   True),
    "K-dave":    ("testbed-cli",   "dave",  None,           ["eoapi-api"],   "testbed-cli",   "Bearer", ["eoapi-users"],    {"email"},                   False),
    "K-other":   ("other-app",     "alice", None,           ["other-api"],   "other-app",     "Bearer", ["eoapi-users"],    {"email"},                   True),
    "K-noaud":   ("noaud-app",     "alice", None,           None,            "noaud-app",     "Bearer", ["eoapi-users"],    {"email"},                   True),
    "K-otheraud": ("other-app-aud", "alice", None,          ["eoapi-api"],   "other-app-aud", "Bearer", ["eoapi-users"],    {"email"},                   True),
    "K-path":    ("path-app",      "alice", None,           ["eoapi-api"],   "path-app",      "Bearer", ["/eoapi-users"],   {"email"},                   True),
}


def check_access(name, c, hdr, jwks_kids):
    client, user, scope, aud, azp, typ, groups, scopes, ev = EXPECTED[name]
    res = {}
    res["iss"] = c.get("iss") == ISSUER
    res["alg"] = hdr.get("alg") == "RS256"
    res["kid_in_jwks"] = hdr.get("kid") in jwks_kids
    res["exp-iat==900"] = c["exp"] - c["iat"] == 900
    res["sub,email present"] = "sub" in c and "email" in c
    res["aud"] = as_list(c.get("aud")) == aud if aud is not None else "aud" not in c
    res["azp"] = c.get("azp") == azp
    res["typ"] = c.get("typ") == typ
    g = c.get("groups")
    res["groups"] = (g in (None, [])) if groups == "ABSENT_OR_EMPTY" else g == groups
    got = set(c.get("scope", "").split())
    if scopes == "BRANCH":
        res["scope"] = "branch a" if got == {"email"} else ("branch b" if got == {"email", "eoapi:write"} else False)
    else:
        res["scope"] = got == scopes
    res["email_verified"] = c.get("email_verified") is ev
    return res


def jwks_set():
    disc = host_json(REALM_PATH + "/.well-known/openid-configuration")
    raw = host_json(path_of(disc["jwks_uri"]))
    ks = PyJWKSet.from_dict({"keys": [k for k in raw["keys"] if k.get("use") == "sig" and k.get("alg") == "RS256"]})
    return disc, raw, {k.key_id: k for k in ks.keys}


def admin_kmap(sec):
    # Read-only use of the bootstrap admin (admin-cli lives in the master realm).
    _, data = host_req("POST", "/realms/master/protocol/openid-connect/token",
                       {"grant_type": "password", "client_id": "admin-cli",
                        "username": sec["KC_BOOTSTRAP_ADMIN_USERNAME"],
                        "password": sec["KC_BOOTSTRAP_ADMIN_PASSWORD"]})
    auth = {"Authorization": "Bearer " + json.loads(data)["access_token"]}
    st, data = host_req("GET", "/admin/realms/eoapi-test/client-scopes", headers=auth)
    scopes = json.loads(data)
    sid = [s["id"] for s in scopes if s["name"] == "eoapi:write"]
    if not sid:
        return {"present": False, "detail": "client scope eoapi:write not found"}
    st, data = host_req("GET", f"/admin/realms/eoapi-test/client-scopes/{sid[0]}/scope-mappings/realm", headers=auth)
    roles = [r["name"] for r in json.loads(data)]
    return {"present": "eoapi-writer" in roles, "realm_roles_in_scope_mappings": roles,
            "client_scope_names": sorted(s["name"] for s in scopes)}
