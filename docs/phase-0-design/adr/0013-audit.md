# ADR-0013 Audit trail
**Status:** Proposed
## Decision
* `audit_event` table: id, occurred_at (UTC), actor_user_id, actor_kind, on_behalf_of, principal_tenant_scope, action, resource_type, resource_id, resource_tenant_id, before/after JSON for configured sensitive fields (values masked per field class), source_ip (D-018), user_agent hash, correlation_id, outcome, `prev_hash`, `hash`.
* Written in the same transaction as the change (service-layer helper). Field change history additionally via django-pghistory (BSD-3) triggers, for full row history on configured models.
* Immutability: `cslms_app` has INSERT/SELECT only. A `BEFORE UPDATE OR DELETE` trigger raises. Only `cslms_owner` can run retention pruning, through a documented, audited procedure that writes a checkpoint record.
* Tamper evidence: `hash = SHA-256(prev_hash || canonical_row)`, computed in a serialised writer (advisory lock) or per-partition chain. `manage.py audit_verify` validates the chain. A daily anchor (last hash) is exported to the backup set and optionally emailed to the security owner.
* Partitioned by month for retention and performance.
* Audit views are themselves permission-scoped. Customer org admins see only their own org's customer-visible audit subset, if enabled.
