"""Role & permission catalog (spec §3.1, revalidation F-02).

Single source of truth: seeded into ``roles``/``permissions``/``role_permissions``
by migration 0003 and used by the API's default-deny checks (AUTH-01, SEC-02).
Permissions are ``module.action`` codes. Workflow transitions are authorised
separately by role (spec §4 matrix) in ``app.modules.workflow.fsm``.
"""

from __future__ import annotations

from dataclasses import dataclass

PERMISSIONS: dict[str, str] = {
    # Organizations / identity
    "org.read": "View organizations in scope",
    "org.manage": "Create/update tenant organizations",
    "user.read": "View users in scope",
    "user.manage": "Create/suspend users and grant roles (any tenant in scope)",
    "user.invite": "Invite end-users into own organization (customer manager)",
    "project.read": "View projects",
    "project.manage": "Create projects, components, customer subscriptions",
    # Work items
    "ticket.create": "Create tickets",
    "ticket.read": "Read tickets in scope",
    "ticket.read_org": "Customer: read all tickets of own organization (not only own)",
    "ticket.read_internal": "Read internal/technical fields and internal notes",
    "ticket.update": "Edit ticket fields",
    "ticket.triage": "Set severity/priority, link duplicates",
    "ticket.assign": "Assign tickets",
    "ticket.create_internal": "Create internal work items (epic/story/task)",
    "comment.public": "Post customer-visible comments",
    "comment.internal": "Post internal notes",
    "attachment.upload": "Upload attachments",
    # Modules 3-6
    "requirement.manage": "Author technical specs, estimates, risk inputs",
    "ccb.manage": "Open/close CCB reviews, manage freeze windows",
    "ccb.vote": "Cast CCB votes",
    "ccb.emergency_signoff": "Emergency fast-track sign-off (CCB-05)",
    "dev.manage": "Boards, sprints, SCM repositories",
    "dev.link_scm": "Link commits/branches/PRs",
    "qa.manage": "Author test cases and suites",
    "qa.execute": "Execute test runs, record results",
    "release.manage": "Manage releases, manifests and release notes",
    # SLA / reporting / platform
    "sla.manage": "Configure calendars and SLA policies",
    "report.read": "Read dashboards and SLA reports",
    "report.export": "Export CSV/XLSX",
    "report.time": "Read other people's logged time (team time reports)",
    "audit.read": "Read audit logs",
    "admin.config": "Global configuration, webhooks, security policies",
}

_STAFF_READ = {"org.read", "user.read", "project.read", "ticket.read", "ticket.read_internal",
               "comment.public", "comment.internal", "attachment.upload", "report.read"}


@dataclass(frozen=True)
class RoleDef:
    code: str
    name: str
    principal_kind: str  # customer | staff
    permissions: frozenset[str]
    description: str = ""


def _role(code: str, name: str, kind: str, perms: set[str], desc: str = "") -> RoleDef:
    unknown = perms - PERMISSIONS.keys()
    if unknown:
        raise ValueError(f"unknown permissions for {code}: {unknown}")
    return RoleDef(code, name, kind, frozenset(perms), desc)


ROLES: dict[str, RoleDef] = {r.code: r for r in [
    _role("customer_user", "Customer End-User", "customer",
          {"ticket.create", "ticket.read", "comment.public", "attachment.upload", "project.read"},
          "Submit and track own requests (PORT-01..06)"),
    _role("customer_manager", "Customer Manager", "customer",
          {"ticket.create", "ticket.read", "ticket.read_org", "comment.public", "attachment.upload",
           "project.read", "user.invite", "user.read", "report.read", "report.export"},
          "All org tickets, SLA reports, invite users, confirm/reopen (AUTH-06)"),
    _role("support_agent", "Support Agent", "staff",
          _STAFF_READ | {"ticket.create", "ticket.update", "ticket.triage", "ticket.assign"},
          "Triage, severity/priority, comments vs notes, duplicates (TRI-01..05)"),
    _role("support_manager", "Support Manager", "staff",
          _STAFF_READ | {"ticket.create", "ticket.update", "ticket.triage", "ticket.assign",
                         "sla.manage", "report.export", "report.time"},
          "Covers spec 'PM' / 'Support Lead'; SLA escalation target (F-02)"),
    _role("solution_architect", "Solution Architect", "staff",
          _STAFF_READ | {"ticket.update", "ticket.create_internal", "requirement.manage", "ccb.vote"},
          "Specs, estimates, dependency graph, risk (REQ-01..05)"),
    _role("software_engineer", "Software Engineer", "staff",
          _STAFF_READ | {"ticket.update", "ticket.create_internal", "dev.link_scm"},
          "Implement, breakdown, SCM links (DEV-01..06)"),
    _role("engineering_lead", "Engineering Lead", "staff",
          _STAFF_READ | {"ticket.update", "ticket.assign", "ticket.create_internal", "dev.link_scm", "dev.manage",
                         "report.time"},
          "Spec matrix 'Lead' (F-02)"),
    _role("qa_engineer", "QA Engineer", "staff",
          _STAFF_READ | {"ticket.create", "ticket.update", "qa.manage", "qa.execute", "report.export"},
          "Test cases, runs, verification (QA-01..08)"),
    _role("ccb_approver", "CCB Approver", "staff",
          _STAFF_READ | {"ccb.vote"}, "Formal change votes (CCB-01..06)"),
    _role("engineering_director", "Engineering Director", "staff",
          _STAFF_READ | {"ccb.vote", "ccb.manage", "ccb.emergency_signoff", "report.export", "report.time"},
          "Emergency CCB dual sign-off (CCB-05, F-02)"),
    _role("release_manager", "Release Manager", "staff",
          _STAFF_READ | {"release.manage", "report.export"}, "Releases and notes (REL-01..05)"),
    _role("system_admin", "System Administrator", "staff",
          {"org.read", "org.manage", "user.read", "user.manage", "project.read", "project.manage",
           "admin.config", "sla.manage", "ccb.emergency_signoff", "ccb.manage"},
          "Platform administration; no business-data read by default (SEC-01..10)"),
    _role("auditor", "Auditor (Read-Only)", "staff",
          {"org.read", "user.read", "project.read", "ticket.read", "ticket.read_internal",
           "audit.read", "report.read", "report.time"},
          "Read-only audit and lifecycle history (SEC-07)"),
]}

CUSTOMER_ROLES = frozenset(c for c, r in ROLES.items() if r.principal_kind == "customer")
STAFF_ROLES = frozenset(c for c, r in ROLES.items() if r.principal_kind == "staff")
