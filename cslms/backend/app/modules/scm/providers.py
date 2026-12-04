"""Provider adapters: verify signatures and normalise GitHub / GitLab / Gitea payloads."""

from __future__ import annotations

import hashlib
import hmac
import re
from dataclasses import dataclass, field
from typing import Any

KEY_RE = re.compile(r"(?<![A-Za-z0-9])([A-Za-z][A-Za-z0-9]{1,9}-\d{1,9})(?![0-9])")
ZERO_SHA = "0" * 40


@dataclass
class PullRequest:
    number: str
    title: str
    url: str
    state: str            # open | merged | closed
    target_branch: str
    source_branch: str
    head_sha: str | None


@dataclass
class ScmEvent:
    delivery_id: str
    event: str
    commits: list[tuple[str, str, str]] = field(default_factory=list)   # (sha, message, url)
    branch_created: str | None = None
    pull_request: PullRequest | None = None
    ci: tuple[str | None, str | None, str] | None = None                # (sha, branch, status)


def keys_in(*texts: str | None) -> set[str]:
    out: set[str] = set()
    for t in texts:
        if t:
            out.update(m.upper() for m in KEY_RE.findall(t))
    return out


def _branch(ref: str | None) -> str | None:
    if ref and ref.startswith("refs/heads/"):
        return ref[len("refs/heads/"):]
    return None


class SignatureError(Exception):
    pass


def verify(provider: str, secret: str, headers: dict[str, str], body: bytes) -> None:
    if provider == "gitlab":
        token = headers.get("x-gitlab-token", "")
        if not token or not hmac.compare_digest(token.encode(), secret.encode()):
            raise SignatureError("invalid token")
        return
    if provider == "github":
        sig = headers.get("x-hub-signature-256", "")
        expected = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    else:  # gitea
        sig = headers.get("x-gitea-signature", "")
        expected = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    if not sig or not hmac.compare_digest(sig.encode(), expected.encode()):
        raise SignatureError("invalid signature")


def delivery_id(provider: str, headers: dict[str, str]) -> str:
    h = {"github": "x-github-delivery", "gitea": "x-gitea-delivery"}.get(provider)
    if h:
        return headers.get(h, "")
    return headers.get("x-gitlab-event-uuid") or headers.get("x-gitlab-webhook-uuid", "")


def event_name(provider: str, headers: dict[str, str]) -> str:
    return headers.get({"github": "x-github-event", "gitea": "x-gitea-event",
                        "gitlab": "x-gitlab-event"}[provider], "")


def _github_like(ev: ScmEvent, p: dict[str, Any]) -> ScmEvent:
    name = ev.event
    if name == "push":
        ev.commits = [(c["id"], c.get("message", ""), c.get("url", "")) for c in p.get("commits") or []]
        if p.get("created") and _branch(p.get("ref")):
            ev.branch_created = _branch(p.get("ref"))
    elif name == "create" and p.get("ref_type") == "branch":
        ev.branch_created = p.get("ref")
    elif name == "pull_request":
        pr = p["pull_request"]
        state = "merged" if pr.get("merged") else pr.get("state", "open")
        ev.pull_request = PullRequest(str(pr["number"]), pr.get("title", ""), pr.get("html_url", ""), state,
                                      pr["base"]["ref"], pr["head"]["ref"], pr["head"].get("sha"))
    elif name == "check_suite" and p.get("action") == "completed":
        cs = p["check_suite"]
        ev.ci = (cs.get("head_sha"), cs.get("head_branch"), "success" if cs.get("conclusion") == "success" else
                 "failure")
    elif name == "status":
        ev.ci = (p.get("sha"), None, {"success": "success", "pending": "pending"}.get(p.get("state"), "failure"))
    return ev


def normalise(provider: str, headers: dict[str, str], p: dict[str, Any]) -> ScmEvent:
    ev = ScmEvent(delivery_id=delivery_id(provider, headers), event=event_name(provider, headers))
    if provider in ("github", "gitea"):
        return _github_like(ev, p)
    # GitLab
    if ev.event == "Push Hook":
        ev.commits = [(c["id"], c.get("message", ""), c.get("url", "")) for c in p.get("commits") or []]
        if p.get("before") == ZERO_SHA and _branch(p.get("ref")):
            ev.branch_created = _branch(p.get("ref"))
    elif ev.event == "Merge Request Hook":
        a = p["object_attributes"]
        state = {"opened": "open", "reopened": "open"}.get(a.get("state"), a.get("state", "open"))
        ev.pull_request = PullRequest(str(a["iid"]), a.get("title", ""), a.get("url", ""), state,
                                      a.get("target_branch", ""), a.get("source_branch", ""),
                                      (a.get("last_commit") or {}).get("id"))
    elif ev.event == "Pipeline Hook":
        a = p["object_attributes"]
        st = a.get("status")
        if st in ("success", "failed", "canceled"):
            ev.ci = (a.get("sha"), a.get("ref"), "success" if st == "success" else "failure")
    return ev
