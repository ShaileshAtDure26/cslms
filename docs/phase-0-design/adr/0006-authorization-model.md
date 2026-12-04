# ADR-0006 Authorization model
**Status:** Proposed
## Decision
`effective(user, action, resource) = permission(role) ∧ scope_grant covers resource ∧ record visibility ∧ field class ∧ workflow guard ∧ not suspended ∧ grant not expired`. Default deny. Any conflict resolves to deny.
* **Permission codes** are module.action strings, e.g. `work_item.read`, `work_item.read_internal`, `work_item.export`, `work_item.bulk_update`, `approval.decide`, `audit.read`, `field.change_visibility`, `tenant.cross_access`. There are separate verbs for create/read/edit/assign/approve/export/delete/administer/view-internal (AZ-13).
* **Roles** are named permission bundles. The 14 system roles are seeded (ROLE-01) and locked. Custom roles are allowed.
* **Role assignment** = (user, role, scope_type, scope_id, valid_from, valid_to, granted_by, reason). scope_type ∈ {GLOBAL, ORGANIZATION, PRODUCT, PROJECT, QUEUE, TEAM}. GLOBAL needs the `tenant.cross_access` meta-permission and is audited.
* **Customer users** hold org-scoped roles only (Requester/Approver/Org Admin) in exactly one org by default (D-011). They cannot hold staff permissions. This is enforced by a principal-kind check.
* **System Administrator** holds technical/config permissions without business-data read. Business access needs a separate, audited grant (§3.1).
* **Access grants** (delegated assistance, AZ-08): time-boxed, reasoned, optionally customer-consented (D-021), auto-expired by a job.
* **Approval delegation** (WF-08) is a different object: delegator, delegate, scope (policy/product), window.
* **Step-up auth:** high-risk permissions (bulk export, visibility change, hard delete, audit read, role grant) need MFA verified within the last N minutes.
* **Explain API** returns the grant chain for admins (AZ-15).
* Implementation: in-house (`access_policy`), with querysets built from grants. Object-permission libraries (django-guardian, rules) are not used for list filtering because they don't compose into a single SQL filter for counts and reports.
