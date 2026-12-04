"""Phase 8.7 — SAML 2.0 single sign-on (SP-initiated: HTTP-Redirect AuthnRequest, HTTP-POST Response).

Security checks on every response (any failure ends the flow with ?sso_error=invalid_token):
* the XML is parsed without DTDs, external entities or network access, with a size limit;
* the signature is verified with the configured IdP certificate, and ONLY the XML returned by the
  verifier is read afterwards (defeats signature-wrapping: unsigned elements are never consulted);
* exactly one Assertion; Issuer = the IdP entityID; InResponseTo = our own single-use request id;
  Destination / Recipient = our ACS URL; Audience = our SP entityID; NotBefore / NotOnOrAfter windows
  (2-minute clock skew); status Success; encrypted assertions are refused (not supported).
Account linking, enforcement, sessions and audit are shared with OIDC (sso._resolve_user / _issue).
"""

from __future__ import annotations

import base64
import datetime as dt
import secrets
import uuid
import zlib
from typing import Any
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import RedirectResponse, Response
from lxml import etree
from signxml import XMLVerifier
from signxml.exceptions import InvalidInput, InvalidSignature
from sqlalchemy import text

from app.core.audit import audit
from app.core.config import get_settings
from app.core.db import SYSTEM_CONTEXT, bind_context
from app.core.principal import utcnow
from app.core.ratelimit import limiter
from app.core.security import sha256_hex

router = APIRouter(prefix="/api/v1/auth/saml", tags=["auth"])

NS = {"samlp": "urn:oasis:names:tc:SAML:2.0:protocol", "saml": "urn:oasis:names:tc:SAML:2.0:assertion"}
SKEW = dt.timedelta(minutes=2)
MAX_RESPONSE = 256 * 1024
_PARSER = etree.XMLParser(resolve_entities=False, no_network=True, dtd_validation=False, load_dtd=False,
                          huge_tree=False, remove_comments=True)
EMAIL_ATTRS = ("email", "mail", "emailaddress", "http://schemas.xmlsoap.org/ws/2005/05/identity/claims/emailaddress",
               "urn:oid:0.9.2342.19200300.100.1.3")
NAME_ATTRS = ("displayname", "name", "http://schemas.microsoft.com/identity/claims/displayname",
              "http://schemas.xmlsoap.org/ws/2005/05/identity/claims/name")


def sp_entity_id() -> str:
    return get_settings().portal_base_url.rstrip("/") + "/api/v1/auth/saml/metadata"


def acs_url() -> str:
    return get_settings().portal_base_url.rstrip("/") + "/api/v1/auth/saml/acs"


def authn_redirect(idp: dict[str, Any], relay_state: str) -> tuple[str, str]:
    """Returns (redirect URL, request id)."""
    rid = "_" + secrets.token_hex(20)
    now = utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")
    xml = (f'<samlp:AuthnRequest xmlns:samlp="{NS["samlp"]}" xmlns:saml="{NS["saml"]}" ID="{rid}" Version="2.0" '
           f'IssueInstant="{now}" Destination="{_esc(idp["saml_sso_url"])}" '
           f'ProtocolBinding="urn:oasis:names:tc:SAML:2.0:bindings:HTTP-POST" AssertionConsumerServiceURL="{_esc(acs_url())}">'
           f'<saml:Issuer>{_esc(sp_entity_id())}</saml:Issuer>'
           f'<samlp:NameIDPolicy Format="urn:oasis:names:tc:SAML:1.1:nameid-format:emailAddress" AllowCreate="true"/>'
           f'</samlp:AuthnRequest>')
    deflated = zlib.compress(xml.encode())[2:-4]                      # raw DEFLATE (HTTP-Redirect binding)
    q = urlencode({"SAMLRequest": base64.b64encode(deflated).decode(), "RelayState": relay_state})
    sep = "&" if "?" in idp["saml_sso_url"] else "?"
    return f"{idp['saml_sso_url']}{sep}{q}", rid


def _esc(v: str) -> str:
    return v.replace("&", "&amp;").replace('"', "&quot;").replace("<", "&lt;")


def _time(v: str | None) -> dt.datetime | None:
    if not v:
        return None
    return dt.datetime.fromisoformat(v.replace("Z", "+00:00"))


class SamlError(Exception):
    pass


def validate_response(raw_b64: str, *, idp: dict[str, Any], request_id: str,
                      now: dt.datetime | None = None) -> dict[str, Any]:
    """Return claims {sub, email, email_verified, name} from a verified SAML Response, or raise SamlError."""
    now = now or utcnow()
    try:
        data = base64.b64decode(raw_b64, validate=True)
    except ValueError:
        raise SamlError("not base64") from None
    if len(data) > MAX_RESPONSE:
        raise SamlError("response too large")
    try:
        root = etree.fromstring(data, parser=_PARSER)
    except etree.XMLSyntaxError:
        raise SamlError("malformed XML") from None
    if root.tag != f"{{{NS['samlp']}}}Response":
        raise SamlError("not a SAML Response")
    if root.find("saml:EncryptedAssertion", NS) is not None:
        raise SamlError("encrypted assertions are not supported")
    if root.get("Destination") and root.get("Destination") != acs_url():
        raise SamlError("wrong destination")
    if root.get("InResponseTo") and not secrets.compare_digest(root.get("InResponseTo", ""), request_id):
        raise SamlError("unsolicited or replayed response")
    status = root.find("samlp:Status/samlp:StatusCode", NS)
    if status is None or status.get("Value") != "urn:oasis:names:tc:SAML:2.0:status:Success":
        raise SamlError("IdP reported failure")
    try:
        results = XMLVerifier().verify(data, x509_cert=idp["saml_certificate"], expect_references=1)
    except (InvalidSignature, InvalidInput, ValueError) as e:
        raise SamlError(f"signature: {type(e).__name__}") from None
    signed = (results[0] if isinstance(results, list) else results).signed_xml
    # Use ONLY the verified XML from here on.
    if signed.tag == f"{{{NS['saml']}}}Assertion":
        assertion = signed
    elif signed.tag == f"{{{NS['samlp']}}}Response":
        found = signed.findall("saml:Assertion", NS)
        if len(found) != 1:
            raise SamlError("expected exactly one assertion")
        assertion = found[0]
    else:
        raise SamlError("unexpected signed element")
    if len(root.findall(".//saml:Assertion", NS)) != 1:
        raise SamlError("expected exactly one assertion")               # no smuggled extra assertions
    issuer = assertion.findtext("saml:Issuer", namespaces=NS)
    if (issuer or "").strip() != idp["saml_entity_id"]:
        raise SamlError("wrong issuer")
    cond = assertion.find("saml:Conditions", NS)
    if cond is None:
        raise SamlError("no conditions")
    nb, noa = _time(cond.get("NotBefore")), _time(cond.get("NotOnOrAfter"))
    if (nb and now + SKEW < nb) or (noa and now - SKEW >= noa):
        raise SamlError("assertion not valid now")
    audiences = [a.text.strip() for a in cond.findall("saml:AudienceRestriction/saml:Audience", NS) if a.text]
    if sp_entity_id() not in audiences:
        raise SamlError("wrong audience")
    sc = assertion.find("saml:Subject/saml:SubjectConfirmation[@Method='urn:oasis:names:tc:SAML:2.0:cm:bearer']"
                        "/saml:SubjectConfirmationData", NS)
    if sc is None:
        raise SamlError("no bearer confirmation")
    if sc.get("Recipient") != acs_url() or not secrets.compare_digest(sc.get("InResponseTo", ""), request_id):
        raise SamlError("subject confirmation mismatch")
    sc_noa = _time(sc.get("NotOnOrAfter"))
    if sc_noa is None or now - SKEW >= sc_noa:
        raise SamlError("subject confirmation expired")
    name_id = (assertion.findtext("saml:Subject/saml:NameID", namespaces=NS) or "").strip()
    if not name_id:
        raise SamlError("no NameID")
    attrs: dict[str, str] = {}
    for a in assertion.findall("saml:AttributeStatement/saml:Attribute", NS):
        val = a.findtext("saml:AttributeValue", namespaces=NS)
        if val:
            attrs[(a.get("Name") or "").lower()] = val.strip()
    email = next((attrs[k] for k in EMAIL_ATTRS if k in attrs), name_id if "@" in name_id else "")
    name = next((attrs[k] for k in NAME_ATTRS if k in attrs), "")
    # A signed assertion from the configured IdP is authoritative for the e-mail it states.
    return {"sub": name_id, "email": email, "email_verified": True, "name": name}


@router.get("/metadata", summary="Service-provider metadata for configuring the IdP")
async def metadata() -> Response:
    xml = (f'<?xml version="1.0"?><md:EntityDescriptor xmlns:md="urn:oasis:names:tc:SAML:2.0:metadata" '
           f'entityID="{_esc(sp_entity_id())}"><md:SPSSODescriptor AuthnRequestsSigned="false" WantAssertionsSigned="true" '
           f'protocolSupportEnumeration="urn:oasis:names:tc:SAML:2.0:protocol">'
           f'<md:NameIDFormat>urn:oasis:names:tc:SAML:1.1:nameid-format:emailAddress</md:NameIDFormat>'
           f'<md:AssertionConsumerService Binding="urn:oasis:names:tc:SAML:2.0:bindings:HTTP-POST" '
           f'Location="{_esc(acs_url())}" index="0" isDefault="true"/></md:SPSSODescriptor></md:EntityDescriptor>')
    return Response(xml, media_type="application/samlmetadata+xml")


@router.post("/acs", summary="Assertion Consumer Service: the IdP posts the SAML Response here",
             dependencies=[Depends(limiter("sso", "login_rate_per_minute"))])
async def acs(request: Request, SAMLResponse: str = Form(..., max_length=400_000),  # noqa: N803
              RelayState: str = Form(default="", max_length=200)):  # noqa: N803
    from app.modules.identity.router import _issue, _set_cookie, _SystemSession
    from app.modules.identity.sso import SsoError, _login_url, _resolve_user
    ip = request.client.host if request.client else None
    async with _SystemSession() as db:
        row = (await db.execute(text("""DELETE FROM sso_login_states WHERE state_hash = :h
                                        RETURNING idp_id, nonce, app, created_at"""),
                                {"h": sha256_hex(RelayState)})).mappings().first() if RelayState else None
        await db.commit()
        await bind_context(db, SYSTEM_CONTEXT)
        if row is None:
            return RedirectResponse(_login_url("portal", "expired"), status_code=303)
        app = row["app"]
        if utcnow() - row["created_at"] > dt.timedelta(minutes=10):
            return RedirectResponse(_login_url(app, "expired"), status_code=303)
        idp = (await db.execute(text("SELECT * FROM identity_providers WHERE id = :i AND is_enabled AND kind = 'saml'"),
                                {"i": row["idp_id"]})).mappings().first()
        try:
            if idp is None:
                raise SsoError("not_configured")
            try:
                claims = validate_response(SAMLResponse, idp=dict(idp), request_id=row["nonce"])
            except SamlError as e:
                await audit(db, actor_id=None, actor_kind="system", action="auth.saml_rejected",
                            entity_type="identity_provider", entity_id=idp["id"], organization_id=idp["organization_id"],
                            after={"reason": str(e)}, ip=ip)
                await db.commit()
                await bind_context(db, SYSTEM_CONTEXT)
                raise SsoError("invalid_token") from None
            user = await _resolve_user(db, dict(idp), claims, ip)
            tokens = await _issue(db, user, uuid.uuid4(), request)
            user.last_login_at, user.failed_logins, user.locked_until = utcnow(), 0, None
            await audit(db, actor_id=user.id, actor_kind=user.kind.value, action="auth.sso_login", entity_type="user",
                        entity_id=user.id, organization_id=user.organization_id,
                        after={"idp": str(idp["id"]), "subject": claims["sub"], "protocol": "saml"}, ip=ip)
            await db.commit()
        except SsoError as e:
            await db.rollback()
            await bind_context(db, SYSTEM_CONTEXT)
            await audit(db, actor_id=None, actor_kind="system", action="auth.sso_failed", entity_type="identity_provider",
                        entity_id=idp["id"] if idp else None, organization_id=idp["organization_id"] if idp else None,
                        after={"reason": e.code, "protocol": "saml"}, ip=ip)
            await db.commit()
            return RedirectResponse(_login_url(app, e.code), status_code=303)
    resp = RedirectResponse(_login_url(app), status_code=303)
    _set_cookie(resp, tokens.refresh_token or "")
    return resp
