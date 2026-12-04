"""Phase 8.1: single sign-on (OIDC) against an in-process mock identity provider."""

from __future__ import annotations

import base64
import hashlib
import json
import time
import uuid
from urllib.parse import parse_qs, urlsplit

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from tests.conftest import PASSWORD

pytestmark = pytest.mark.asyncio(loop_scope="session")

CLIENT_ID, CLIENT_SECRET = "cslms-test-client", "s3cr3t-value"


class MockIdP:
    """Minimal OIDC provider: discovery, JWKS, token endpoint. Claims are set per test."""

    def __init__(self, issuer: str):
        self.issuer = issuer
        self.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(self.key.public_key()))
        self.jwks = {"keys": [{**jwk, "kid": "k1", "use": "sig", "alg": "RS256"}]}
        self.claims: dict = {}
        self.overrides: dict = {}
        self.alg = "RS256"
        self.last_token_request: dict = {}

    def id_token(self, nonce: str) -> str:
        now = int(time.time())
        claims = {"iss": self.issuer, "aud": CLIENT_ID, "iat": now, "exp": now + 300, "nonce": nonce, **self.claims,
                  **self.overrides}
        if self.alg == "HS256":
            return jwt.encode(claims, "x" * 32, algorithm="HS256", headers={"kid": "k1"})
        return jwt.encode(claims, self.key, algorithm="RS256", headers={"kid": "k1"})

    def handler(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url == f"{self.issuer}/.well-known/openid-configuration":
            return httpx.Response(200, json={"issuer": self.issuer, "authorization_endpoint": f"{self.issuer}/authorize",
                                             "token_endpoint": f"{self.issuer}/token", "jwks_uri": f"{self.issuer}/jwks"})
        if url == f"{self.issuer}/jwks":
            return httpx.Response(200, json=self.jwks)
        if url == f"{self.issuer}/token":
            form = dict(parse_qs(request.content.decode()))
            self.last_token_request = {k: v[0] for k, v in form.items()}
            if self.last_token_request.get("client_secret") != CLIENT_SECRET:
                return httpx.Response(401, json={"error": "invalid_client"})
            return httpx.Response(200, json={"access_token": "at", "token_type": "Bearer",
                                             "id_token": self.id_token(self.nonce)})
        return httpx.Response(404)


@pytest.fixture
def idp(monkeypatch):
    from app.core.config import get_settings
    from app.modules.identity import sso
    issuer = f"https://idp-{uuid.uuid4().hex[:8]}.test/realm"
    m = MockIdP(issuer)
    monkeypatch.setattr(get_settings(), "sso_allow_insecure_issuers", True)
    monkeypatch.setattr(sso, "transport", httpx.MockTransport(m.handler))
    return m


async def _org(owner, world, code: str) -> uuid.UUID:
    oid = uuid.uuid4()
    await owner.execute("INSERT INTO organizations (id, name, short_code, kind) VALUES ($1, $2, $3, 'customer')",
                        oid, f"{code} Corp", code)
    await owner.execute("INSERT INTO project_customers (project_id, organization_id) VALUES ($1, $2)", world.project, oid)
    return oid


async def _configure(client, h, oid, idp: MockIdP, domain: str, **extra):
    r = await client.put(f"/api/v1/organizations/{oid}/identity-provider", headers=h("admin"), json={
        "display_name": "Corp Entra ID", "issuer": idp.issuer, "client_id": CLIENT_ID, "client_secret": CLIENT_SECRET,
        "email_domains": [domain], **extra})
    assert r.status_code == 200, r.text
    return r.json()


async def _sso(client, idp: MockIdP, email: str, app: str = "portal", code: str = "auth-code") -> httpx.Response:
    start = await client.get("/api/v1/auth/sso/start", params={"email": email, "app": app})
    assert start.status_code == 302, start.text
    loc = urlsplit(start.headers["location"])
    if not loc.netloc:                       # redirected straight back to the login page with an error
        return start
    q = {k: v[0] for k, v in parse_qs(loc.query).items()}
    assert q["code_challenge_method"] == "S256" and q["login_hint"] == email
    idp.nonce, idp.state, idp.challenge = q["nonce"], q["state"], q["code_challenge"]
    return await client.get("/api/v1/auth/sso/callback", params={"code": code, "state": q["state"]})


def _err(r: httpx.Response) -> str | None:
    q = parse_qs(urlsplit(r.headers["location"]).query)
    return q.get("sso_error", [None])[0]


async def test_sso_full_login_links_invited_user(client, h, world, owner, idp):
    oid = await _org(owner, world, "SSOA")
    cfg = await _configure(client, h, oid, idp, "ssoa.example")
    assert cfg["identity_provider"]["has_secret"] and "client_secret" not in json.dumps(cfg)
    assert cfg["redirect_uri"].endswith("/api/v1/auth/sso/callback")
    u = await client.post("/api/v1/users", headers=h("admin"), json={
        "email": "una@ssoa.example", "display_name": "Una SSO", "organization_id": str(oid), "role": "customer_user"})
    assert u.status_code == 201 and u.json()["status"] == "invited"

    assert (await client.post("/api/v1/auth/sso/discover", json={"email": "anyone@SSOA.example"})).json() == {
        "sso": True, "provider": "Corp Entra ID", "required": False}
    assert (await client.post("/api/v1/auth/sso/discover", json={"email": "x@elsewhere.example"})).json() == {"sso": False}

    idp.claims = {"sub": "entra-oid-1", "email": "una@ssoa.example", "email_verified": True, "name": "Una"}
    r = await _sso(client, idp, "una@ssoa.example")
    assert r.status_code == 302 and r.headers["location"] == "/portal/", r.headers.get("location")
    # PKCE: the verifier sent to the token endpoint matches the challenge sent to the browser
    v = idp.last_token_request["code_verifier"]
    assert base64.urlsafe_b64encode(hashlib.sha256(v.encode()).digest()).rstrip(b"=").decode() == idp.challenge
    rt = r.cookies.get("cslms_rt")
    assert rt
    client.cookies.clear()
    tok = (await client.post("/api/v1/auth/refresh", json={"refresh_token": rt})).json()["access_token"]
    me = (await client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {tok}"})).json()
    assert me["email"] == "una@ssoa.example"
    row = await owner.fetchrow("SELECT status::text, external_subject FROM users WHERE email = 'una@ssoa.example'")
    assert row["status"] == "active" and row["external_subject"] == "entra-oid-1"
    assert await owner.fetchval("SELECT count(*) FROM audit_logs WHERE action = 'auth.sso_login' "
                                "AND entity_id = $1", uuid.UUID(u.json()["id"])) == 1

    # The state is single use
    replay = await client.get("/api/v1/auth/sso/callback", params={"code": "auth-code", "state": idp.state})
    assert _err(replay) == "expired"
    # Second login matches by subject, even if the IdP's e-mail changed
    idp.claims = {"sub": "entra-oid-1", "email": "una.renamed@ssoa.example", "email_verified": True}
    assert (await _sso(client, idp, "una@ssoa.example")).headers["location"] == "/portal/"
    client.cookies.clear()


async def test_sso_rejections(client, h, world, owner, idp):
    oid = await _org(owner, world, "SSOB")
    await _configure(client, h, oid, idp, "ssob.example")
    await client.post("/api/v1/users", headers=h("admin"), json={
        "email": "bo@ssob.example", "display_name": "Bo", "organization_id": str(oid), "role": "customer_user",
        "password": PASSWORD})
    base = {"sub": "sub-bo", "email": "bo@ssob.example", "email_verified": True}

    async def attempt(**over) -> str | None:
        idp.claims, idp.overrides = dict(base), over
        r = await _sso(client, idp, "bo@ssob.example")
        client.cookies.clear()
        return _err(r)

    assert await attempt(nonce="forged") == "invalid_token"
    assert await attempt(aud="someone-else") == "invalid_token"
    assert await attempt(iss="https://evil.test/realm") == "invalid_token"
    assert await attempt(exp=int(time.time()) - 3600) == "invalid_token"
    idp.alg = "HS256"
    assert await attempt() == "invalid_token"                 # symmetric / attacker-chosen algorithms refused
    idp.alg = "RS256"
    assert await attempt(email_verified=False) == "email_unverified"
    assert await attempt(email="stranger@ssob.example", sub="sub-x") == "no_account"
    assert await attempt(email="bo@other.example", sub="sub-y") == "domain"
    await owner.execute("UPDATE users SET status = 'suspended' WHERE email = 'bo@ssob.example'")
    assert await attempt() == "suspended"
    await owner.execute("UPDATE users SET status = 'active' WHERE email = 'bo@ssob.example'")
    assert await attempt() is None                             # and finally it works
    err = await client.get("/api/v1/auth/sso/callback", params={"error": "access_denied", "state": "nope"})
    assert _err(err) == "expired"
    n = await owner.fetchval("SELECT count(*) FROM audit_logs WHERE action = 'auth.sso_failed' AND organization_id = $1", oid)
    assert n >= 8


async def test_jit_provisioning_creates_customer_end_users_only(client, h, world, owner, idp):
    oid = await _org(owner, world, "SSOC")
    await _configure(client, h, oid, idp, "ssoc.example", jit_provisioning=True)
    idp.claims = {"sub": "new-1", "email": "newbie@ssoc.example", "email_verified": True, "name": "New Bie"}
    r = await _sso(client, idp, "newbie@ssoc.example")
    client.cookies.clear()
    assert r.headers["location"] == "/portal/"
    roles = await owner.fetch("""SELECT ur.role_code FROM user_roles ur JOIN users u ON u.id = ur.user_id
                                 WHERE u.email = 'newbie@ssoc.example'""")
    assert [x["role_code"] for x in roles] == ["customer_user"]
    bad = await client.put(f"/api/v1/organizations/{world.internal_org}/identity-provider", headers=h("admin"), json={
        "display_name": "Staff IdP", "issuer": idp.issuer, "client_id": "c", "client_secret": "s",
        "email_domains": ["vendor.example"], "jit_provisioning": True})
    assert bad.status_code == 422


async def test_enforced_sso_disables_passwords_and_delegates_mfa(client, h, world, owner, idp):
    oid = await _org(owner, world, "SSOD")
    await client.post("/api/v1/users", headers=h("admin"), json={
        "email": "dee@ssod.example", "display_name": "Dee", "organization_id": str(oid), "role": "customer_manager",
        "password": PASSWORD})
    assert (await client.post("/api/v1/auth/login", json={"email": "dee@ssod.example", "password": PASSWORD})).status_code == 200
    await owner.execute("UPDATE organizations SET settings = settings || '{\"require_mfa\": true}' WHERE id = $1", oid)
    await _configure(client, h, oid, idp, "ssod.example", enforce_sso=True)
    r = await client.post("/api/v1/auth/login", json={"email": "dee@ssod.example", "password": PASSWORD})
    assert r.status_code == 401 and "single sign-on" in r.json()["detail"]
    before = await owner.fetchval("SELECT count(*) FROM user_tokens WHERE purpose = 'password_reset'")
    assert (await client.post("/api/v1/auth/password/forgot", json={"email": "dee@ssod.example"})).status_code == 202
    assert await owner.fetchval("SELECT count(*) FROM user_tokens WHERE purpose = 'password_reset'") == before
    assert (await client.post("/api/v1/auth/sso/discover", json={"email": "dee@ssod.example"})).json()["required"] is True
    idp.claims = {"sub": "dee", "email": "dee@ssod.example", "email_verified": True}
    r = await _sso(client, idp, "dee@ssod.example")
    rt = r.cookies.get("cslms_rt")
    client.cookies.clear()
    tok = (await client.post("/api/v1/auth/refresh", json={"refresh_token": rt})).json()["access_token"]
    me = await client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {tok}"})
    assert me.json()["mfa_required"] is False                       # the IdP is responsible for MFA
    assert (await client.get("/api/v1/tickets", headers={"Authorization": f"Bearer {tok}"})).status_code == 200


async def test_admin_rules(client, h, world, owner, idp):
    a, b = await _org(owner, world, "SSOE"), await _org(owner, world, "SSOF")
    await _configure(client, h, a, idp, "shared.example")
    clash = await client.put(f"/api/v1/organizations/{b}/identity-provider", headers=h("admin"), json={
        "display_name": "x", "issuer": idp.issuer, "client_id": "c", "client_secret": "s", "email_domains": ["shared.example"]})
    assert clash.status_code == 422
    assert (await client.get(f"/api/v1/organizations/{a}/identity-provider", headers=h("alice"))).status_code == 404
    assert (await client.get(f"/api/v1/organizations/{a}/identity-provider", headers=h("dev"))).status_code == 403
    nodom = await client.put(f"/api/v1/organizations/{b}/identity-provider", headers=h("admin"), json={
        "display_name": "x", "issuer": idp.issuer, "client_id": "c", "client_secret": "s", "enforce_sso": True})
    assert nodom.status_code == 422
    lockout = await client.put(f"/api/v1/organizations/{world.internal_org}/identity-provider", headers=h("admin"), json={
        "display_name": "Staff", "issuer": idp.issuer, "client_id": "c", "client_secret": "s",
        "email_domains": ["not-my-domain.example"], "enforce_sso": True})
    assert lockout.status_code == 422 and "lock you out" in lockout.text
    ok = (await client.post(f"/api/v1/organizations/{a}/identity-provider/test", headers=h("admin"))).json()
    assert ok["ok"] is True and ok["signing_keys"] == 1
    # Secret is kept when omitted on update, and never returned
    upd = await client.put(f"/api/v1/organizations/{a}/identity-provider", headers=h("admin"), json={
        "display_name": "Renamed", "issuer": idp.issuer, "client_id": CLIENT_ID, "email_domains": ["shared.example"]})
    assert upd.status_code == 200 and upd.json()["identity_provider"]["display_name"] == "Renamed"
    assert (await client.delete(f"/api/v1/organizations/{a}/identity-provider", headers=h("admin"))).status_code == 204
    assert (await client.post("/api/v1/auth/sso/discover", json={"email": "x@shared.example"})).json() == {"sso": False}


async def test_production_refuses_insecure_issuers():
    from app.core.config import Settings
    s = Settings(environment="production", sso_allow_insecure_issuers=True,
                 jwt_secret="p" * 40, data_encryption_key=base64.urlsafe_b64encode(b"k" * 32).decode())
    with pytest.raises(RuntimeError, match="INSECURE_ISSUERS"):
        s.assert_safe_for_production()
