"""Pure unit tests (no database)."""

from app.core.rbac import CUSTOMER_ROLES, PERMISSIONS, ROLES
from app.core.sanitize import clean_text, csv_safe
from app.models import Status
from app.modules.workflow.fsm import CUSTOMER_STAGE, TRANSITIONS


def test_sec_t05_csv_formula_injection_neutralised():
    assert csv_safe("=CMD|' /C calc'!A0") == "'=CMD|' /C calc'!A0"
    for p in ("+1", "-1", "@SUM(A1)", "\tx", "\rx"):
        assert csv_safe(p).startswith("'")
    assert csv_safe("normal") == "normal" and csv_safe(None) == ""


def test_clean_text_strips_markup_keeps_text():
    assert clean_text("<script>alert(1)</script>hi") == "hi"
    assert clean_text("a < b and c > d") == "a < b and c > d"
    assert clean_text("&lt;img src=x onerror=1&gt;ok") == "ok"
    assert clean_text("line1\nline2\x00") == "line1\nline2"


def test_every_state_has_customer_label_and_exits_except_terminal():
    for s in Status:
        assert s in CUSTOMER_STAGE
    exits = {frm for frm, _ in TRANSITIONS}
    assert set(Status) - exits == {Status.duplicate}   # duplicate is final; everything else can move


def test_transition_roles_exist():
    for rule in TRANSITIONS.values():
        assert rule.roles <= ROLES.keys()


def test_customer_roles_have_no_internal_permissions():
    internal = {"ticket.read_internal", "comment.internal", "ccb.vote", "audit.read", "user.manage"}
    for code in CUSTOMER_ROLES:
        assert not ROLES[code].permissions & internal
    assert all(p in PERMISSIONS for r in ROLES.values() for p in r.permissions)


def test_system_admin_has_no_ticket_read():
    assert "ticket.read" not in ROLES["system_admin"].permissions
