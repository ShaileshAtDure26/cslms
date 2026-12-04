"""Phase 8.7: SAML 2.0 SSO — happy path and the classic attacks."""

from __future__ import annotations

import base64
import datetime as dt
import uuid
import zlib
from urllib.parse import parse_qs, urlsplit

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
from lxml import etree
from signxml import XMLSigner

pytestmark = pytest.mark.asyncio(loop_scope="session")

NSP, NSA = "urn:oasis:names:tc:SAML:2.0:protocol", "urn:oasis:names:tc:SAML:2.0:assertion"
IDP_ENTITY = "https://idp.saml.test/entity"


def _keypair():
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "test idp")])
    now = dt.datetime.now(dt.UTC)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(now - dt.timedelta(days=1))
            .not_valid_after(now + dt.timedelta(days=365)).sign(key, hashes.SHA256()))
    return (key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()),
            cert.public_bytes(serialization.Encoding.PEM))


KEY, CERT = _keypair()
EVIL_KEY, EVIL_CERT = _keypair()


def _ts(d: dt.timedelta = dt.timedelta()) -> str:
    return (dt.datetime.now(dt.UTC) + d).strftime("%Y-%m-%dT%H:%M:%SZ")


def _assertion(aid: str, *, name_id: str, request_id: str, audience: str, acs: str,
               not_after: dt.timedelta = dt.timedelta(minutes=5)) -> etree._Element:
    return etree.fromstring(f"""<saml:Assertion xmlns:saml="{NSA}" ID="{aid}" Version="2.0" IssueInstant="{_ts()}">
  <saml:Issuer>{IDP_ENTITY}</saml:Issuer>
  <saml:Subject><saml:NameID Format="urn:oasis:names:tc:SAML:1.1:nameid-format:emailAddress">{name_id}</saml:NameID>
    <saml:SubjectConfirmation Method="urn:oasis:names:tc:SAML:2.0:cm:bearer">
      <saml:SubjectConfirmationData Recipient="{acs}" InResponseTo="{request_id}" NotOnOrAfter="{_ts(not_after)}"/>
    </saml:SubjectConfirmation></saml:Subject>
  <saml:Conditions NotBefore="{_ts(-dt.timedelta(minutes=1))}" NotOnOrAfter="{_ts(not_after)}">
    <saml:AudienceRestriction><saml:Audience>{audience}</saml:Audience></saml:AudienceRestriction></saml:Conditions>
  <saml:AttributeStatement><saml:Attribute Name="email"><saml:AttributeValue>{name_id}</saml:AttributeValue></saml:Attribute>
  </saml:AttributeStatement></saml:Assertion>""".encode())


def build_response(*, request_id: str, name_id: str, key=KEY, cert=CERT, audience: str | None = None,
                   not_after=dt.timedelta(minutes=5), tamper=None, wrap: str | None = None) -> str:
    from app.modules.identity.saml import acs_url, sp_entity_id
    resp = etree.fromstring(f"""<samlp:Response xmlns:samlp="{NSP}" xmlns:saml="{NSA}" ID="_r{uuid.uuid4().hex}"
        Version="2.0" IssueInstant="{_ts()}" Destination="{acs_url()}" InResponseTo="{request_id}">
      <saml:Issuer>{IDP_ENTITY}</saml:Issuer>
      <samlp:Status><samlp:StatusCode Value="urn:oasis:names:tc:SAML:2.0:status:Success"/></samlp:Status>
    </samlp:Response>""".encode())
    aid = "_a" + uuid.uuid4().hex
    a = _assertion(aid, name_id=name_id, request_id=request_id, audience=audience or sp_entity_id(), acs=acs_url(),
                   not_after=not_after)
    # Exclusive canonicalization, as real IdPs (ADFS, Okta, Shibboleth) use for assertions embedded in a Response.
    signed = XMLSigner(signature_algorithm="rsa-sha256", digest_algorithm="sha256",
                       c14n_algorithm="http://www.w3.org/2001/10/xml-exc-c14n#").sign(
        a, key=key, cert=cert, reference_uri=f"#{aid}")
    resp.append(signed)
    if tamper:
        tamper(signed)
    if wrap:                                   # signature-wrapping: an unsigned assertion placed first
        evil = _assertion("_evil", name_id=wrap, request_id=request_id, audience=audience or sp_entity_id(),
                          acs=acs_url())
        resp.insert(2, evil)
    return base64.b64encode(etree.tostring(resp)).decode()


@pytest.fixture
def insecure(monkeypatch):
    from app.core.config import get_settings
    monkeypatch.setattr(get_settings(), "sso_allow_insecure_issuers", True)


async def _setup(client, h, owner, world, code: str, domain: str):
    oid = uuid.uuid4()
    await owner.execute("INSERT INTO organizations (id, name, short_code, kind) VALUES ($1, $2, $3, 'customer')",
                        oid, f"{code} SAML Co", code)
    r = await client.put(f"/api/v1/organizations/{oid}/identity-provider", headers=h("admin"), json={
        "kind": "saml", "display_name": "Corp ADFS", "saml_entity_id": IDP_ENTITY,
        "saml_sso_url": "https://idp.saml.test/adfs/ls", "saml_certificate": CERT.decode(), "email_domains": [domain]})
    assert r.status_code == 200, r.text
    assert r.json()["identity_provider"]["kind"] == "saml" and r.json()["saml"]["acs_url"].endswith("/auth/saml/acs")
    return oid


async def _start(client, email: str) -> tuple[str, str]:
    r = await client.get("/api/v1/auth/sso/start", params={"email": email, "app": "portal"})
    assert r.status_code == 302
    loc = urlsplit(r.headers["location"])
    assert loc.netloc == "idp.saml.test"
    q = {k: v[0] for k, v in parse_qs(loc.query).items()}
    req = etree.fromstring(zlib.decompress(base64.b64decode(q["SAMLRequest"]), -15))
    assert req.get("AssertionConsumerServiceURL").endswith("/api/v1/auth/saml/acs")
    return q["RelayState"], req.get("ID")


async def _post(client, relay: str, saml_response: str):
    r = await client.post("/api/v1/auth/saml/acs", data={"SAMLResponse": saml_response, "RelayState": relay})
    assert r.status_code == 303, r.text
    return r


def _err(r) -> str | None:
    return parse_qs(urlsplit(r.headers["location"]).query).get("sso_error", [None])[0]


async def test_saml_login_and_attacks(client, h, world, owner, insecure):
    oid = await _setup(client, h, owner, world, "SAMLA", "samla.example")
    await client.post("/api/v1/users", headers=h("admin"), json={
        "email": "sam@samla.example", "display_name": "Sam SAML", "organization_id": str(oid), "role": "customer_user"})
    await client.post("/api/v1/users", headers=h("admin"), json={
        "email": "victim@samla.example", "display_name": "Victim", "organization_id": str(oid), "role": "customer_manager"})

    async def attempt(**kw):
        relay, rid = await _start(client, "sam@samla.example")
        r = await _post(client, relay, build_response(request_id=rid, name_id="sam@samla.example", **kw))
        client.cookies.clear()
        return r

    def tamper(a):
        a.find(f"{{{NSA}}}Subject/{{{NSA}}}NameID").text = "victim@samla.example"
    assert _err(await attempt(tamper=tamper)) == "invalid_token"                 # edited after signing
    assert _err(await attempt(wrap="victim@samla.example")) == "invalid_token"   # signature wrapping
    assert _err(await attempt(key=EVIL_KEY, cert=EVIL_CERT)) == "invalid_token"  # signed by someone else
    assert _err(await attempt(audience="https://another-sp.example")) == "invalid_token"
    assert _err(await attempt(not_after=-dt.timedelta(minutes=10))) == "invalid_token"
    relay, rid = await _start(client, "sam@samla.example")
    other_relay, _ = await _start(client, "sam@samla.example")
    r = await _post(client, other_relay, build_response(request_id=rid, name_id="sam@samla.example"))  # wrong request
    assert _err(r) == "invalid_token"
    client.cookies.clear()

    ok = await _post(client, relay, build_response(request_id=rid, name_id="sam@samla.example"))
    assert ok.headers["location"] == "/portal/" and ok.cookies.get("cslms_rt")
    client.cookies.clear()
    row = await owner.fetchrow("SELECT status::text, external_subject FROM users WHERE email = 'sam@samla.example'")
    assert row["status"] == "active" and row["external_subject"] == "sam@samla.example"
    assert await owner.fetchval("SELECT status::text FROM users WHERE email = 'victim@samla.example'") == "invited"
    replay = await _post(client, relay, build_response(request_id=rid, name_id="sam@samla.example"))
    assert _err(replay) == "expired"
    n = await owner.fetchval("SELECT count(*) FROM audit_logs WHERE action = 'auth.saml_rejected' AND organization_id = $1", oid)
    assert n >= 6


async def test_saml_metadata_and_admin_validation(client, h, world, owner, insecure):
    md = await client.get("/api/v1/auth/saml/metadata")
    assert md.status_code == 200 and b"AssertionConsumerService" in md.content
    assert b"/api/v1/auth/saml/acs" in md.content
    oid = uuid.uuid4()
    await owner.execute("INSERT INTO organizations (id, name, short_code, kind) VALUES ($1, 'SAMLB Co', 'SAMLB', 'customer')", oid)
    base = {"kind": "saml", "display_name": "Corp IdP", "saml_entity_id": IDP_ENTITY, "saml_sso_url": "https://idp.saml.test/sso",
            "email_domains": ["samlb.example"]}
    bad = await client.put(f"/api/v1/organizations/{oid}/identity-provider", headers=h("admin"),
                           json={**base, "saml_certificate": "not a certificate"})
    assert bad.status_code == 422 and "X.509" in bad.text
    nocert = await client.put(f"/api/v1/organizations/{oid}/identity-provider", headers=h("admin"), json=base)
    assert nocert.status_code == 422 and "certificate is required" in nocert.text
    bare = "".join(CERT.decode().splitlines()[1:-1])                              # IdPs often show bare base64
    ok = await client.put(f"/api/v1/organizations/{oid}/identity-provider", headers=h("admin"),
                          json={**base, "saml_certificate": bare})
    assert ok.status_code == 200, ok.text
    assert ok.json()["identity_provider"]["has_certificate"] is True
    t = (await client.post(f"/api/v1/organizations/{oid}/identity-provider/test", headers=h("admin"))).json()
    assert t["ok"] is True and t["certificate_expires_in_days"] > 300
