# CSLMS — Logical Data Model (Phase 0 proposal)

Conventions: every table has `id uuid` (UUIDv7) PK, `created_at`, `updated_at` (timestamptz, UTC), `created_by`, `updated_by`. Soft-deletable tables add `deleted_at`, `deleted_by`, `delete_reason`. Tenant-owned tables have `tenant_id uuid` (see §3). Physical design (indexes, partitions) is refined per phase. Every change ships as a migration.

## 1. Entity overview

```mermaid
erDiagram
  ORGANIZATION ||--o{ CONTACT : has
  ORGANIZATION ||--o{ SERVICE_AGREEMENT : has
  ORGANIZATION ||--o{ WORK_ITEM : owns
  USER ||--o{ ROLE_ASSIGNMENT : holds
  ROLE ||--o{ ROLE_ASSIGNMENT : grants
  ROLE ||--o{ ROLE_PERMISSION : contains
  USER ||--o{ ACCESS_GRANT : receives
  PRODUCT ||--o{ PROJECT : contains
  PROJECT ||--o{ WORK_ITEM : scopes
  WORK_ITEM_TYPE ||--o{ WORK_ITEM : types
  WORK_ITEM_TYPE ||--o{ FIELD_DEFINITION : defines
  WORK_ITEM ||--o{ FIELD_VALUE : has
  WORK_ITEM ||--o{ WORK_ITEM_REVISION : versions
  WORK_ITEM ||--o{ COMMENT : has
  WORK_ITEM ||--o{ ATTACHMENT : has
  WORK_ITEM ||--o{ WORK_ITEM_LINK : source
  WORKFLOW_DEFINITION ||--o{ WORKFLOW_VERSION : versions
  WORKFLOW_VERSION ||--o{ STATE : has
  WORKFLOW_VERSION ||--o{ TRANSITION : has
  WORK_ITEM }o--|| WORKFLOW_VERSION : pinned_to
  WORK_ITEM ||--o{ TRANSITION_HISTORY : logs
  APPROVAL_POLICY ||--o{ APPROVAL_STEP_DEF : defines
  WORK_ITEM ||--o{ APPROVAL_REQUEST : requires
  APPROVAL_REQUEST ||--o{ APPROVAL_DECISION : collects
  APPROVAL_DECISION }o--|| WORK_ITEM_REVISION : binds
  WORK_ITEM ||--o{ SLA_CLOCK : measures
  SLA_CLOCK ||--o{ SLA_PAUSE : pauses
  SLA_POLICY ||--o{ SLA_CLOCK : governs
  BUSINESS_CALENDAR ||--o{ SLA_POLICY : uses
  WORK_ITEM ||--o| RELEASE_DETAIL : extends
  WORK_ITEM ||--o| TEST_CASE_DETAIL : extends
  RELEASE_DETAIL ||--o{ DEPLOYMENT : records
  TEST_RUN ||--o{ TEST_RESULT : contains
  TEST_RESULT }o--|| TEST_CASE_REVISION : executes
  OUTBOX_EVENT ||--o{ NOTIFICATION : produces
  NOTIFICATION ||--o{ DELIVERY_ATTEMPT : tries
  SAVED_QUERY ||--o{ DASHBOARD_WIDGET : feeds
```

## 2. Entities by module

### identity_access
| Entity | Key attributes | Notes |
|---|---|---|
| `user` | email (citext unique), display_name, kind (CUSTOMER/STAFF/SERVICE), status (INVITED/ACTIVE/SUSPENDED/DEACTIVATED), home_org_id (customers), timezone, locale, last_login_at, mfa_required | Customer users have exactly one home org (D-011) |
| `credential`, `mfa_authenticator` | managed by allauth | |
| `user_session` | user, session_key_hash, created, last_seen, ip, ua_hash, revoked_at | Enables revoke-all |
| `api_token` | owner user/service, token_hash, prefix, scopes (permission subset), scope_grants, expires_at, last_used_at, revoked_at | |
| `role` | key, name, is_system, principal_kind (CUSTOMER/STAFF) | 14 seeded |
| `permission`, `role_permission` | code (module.action) | |
| `role_assignment` | user, role, scope_type, scope_id, valid_from/to, granted_by, reason | Audited |
| `access_grant` | grantee, tenant, scope, purpose, approver, customer_consent_by?, starts/ends, revoked_at | Delegated assistance |
| `idp_connection` | protocol (OIDC/SAML), bound_org_id or STAFF, group_role_mappings JSON | |
| `terms_version`, `terms_acceptance` | | FR-IAM-05 |

### organizations_customers / catalog
| Entity | Key attributes |
|---|---|
| `organization` | name, short_code (unique, immutable, used in display keys), status, branding JSON, default_timezone, mfa_policy, data_residency_note |
| `contact` | org, user?, name, email, phone, role labels |
| `service_agreement` | org, tier, sla_policy_set, calendar, valid_from/to, approval_policy_overrides | **New** entity (gap D-012) |
| `product`, `product_version/component` | key, name, owner |
| `project` | product, key, name, status, customer orgs M2M (`project_customer`) |
| `team`, `team_member`, `queue` | queue = intake/triage bucket with routing rules |
| `environment` | name, kind (dev/test/stage/prod), product |

### work_items
| Entity | Key attributes | Notes |
|---|---|---|
| `work_item_type` | key (REQ, ENH, CR, INC, SR, DEF, TASK, TEST, RISK, REL), name, ownership_mode (CUSTOMER/INTERNAL/EITHER), workflow_definition, severity_enabled, form_layout JSON, display_prefix | |
| `work_item` | display_key (unique), type, tenant_id (nullable per ownership), ownership, title, description (markdown), status_state_id, workflow_version_id, priority, severity, product, project, queue, reporter, assignee, owner, due/target dates, resolution_code, customer_resolution_summary (PUBLIC), internal_resolution (INTERNAL), tags[], current_revision_id, search_vector_public, search_vector_internal, deleted_at | Check: `(ownership='INTERNAL') = (tenant_id IS NULL)` |
| `field_definition` | type, key, label, data_type (text/number/date/select/multiselect/user/url/bool), options, required_rule, conditional_rule, visibility_class (PUBLIC/INTERNAL/RESTRICTED+perm), is_material_for_approval, queryable | |
| `field_value` | work_item, field_definition, typed columns (value_text, value_number, value_date, value_bool, value_json, value_user), tenant_id | Typed EAV for indexability; promote hot fields to columns later |
| `work_item_revision` | work_item, number, snapshot JSON (title, description, material fields, acceptance criteria), content_hash, created_by | Immutable; approvals bind here |
| `comment` | work_item, tenant_id, visibility (PUBLIC/INTERNAL; default INTERNAL), body, body_html_sanitized, author, source (portal/workspace/email/api), edited_at | Internal notes = `visibility=INTERNAL` comments **plus** distinct UI/API resource type |
| `attachment` | work_item/comment, tenant_id, visibility (default INTERNAL for staff uploads, PUBLIC for customer uploads), storage_key, filename, size, sha256, mime_detected, scan_status, retention_until | |
| `work_item_link` | source, target, link_type (parent_of, blocks, duplicates, relates_to, derived_from, implements, tests, release_member), source_tenant, target_tenant, created_by | Trigger enforces D-010 tenant rule |
| `watcher` | work_item, user | Recipient eligibility re-checked at send |
| `work_log` (R2) | item, user, minutes, date, note, visibility RESTRICTED | |
| `id_counter` | scope (tenant_id or INTERNAL), type, next_value | Row-locked allocation (ADR-0017) |

### workflow_engine
`workflow_definition`, `workflow_version` (status, activated_at, activated_by, checksum), `state` (key, category, customer_label, sla_behaviour), `transition` (key, from_state, to_state, permissions, conditions JSON, required_fields, validators JSON, approval_policy_ref, actions JSON, reason_required, is_emergency), `transition_history` (item, from, to, transition, actor, on_behalf_of, reason, revision_id, at), `automation_rule`, `automation_execution` (rule, event_id, idempotency_key unique, status, attempts, log).

### approvals_change_control
`approval_policy` (criteria: type/risk/priority/product/agreement tier → steps), `approval_step_def` (order, mode ALL/ANY/N_OF, approver selector: role@scope, named users, customer approver of owning org), `approval_request` (item, policy, revision_id, status, stale_reason), `approval_decision` (request, step, approver, on_behalf_of/delegation_id, decision APPROVE/REJECT/ABSTAIN, comment, revision_id, decided_at — **immutable**), `approval_delegation` (delegator, delegate, scope, starts/ends, reason), `impact_assessment` (item, effort, cost (RESTRICTED), architecture, security_privacy, integrations, migration, testing, schedule, completed_by/at), `emergency_change_record` (justification, emergency_approver, retrospective_due, retrospective_item_id).

### support_sla
`business_calendar` (timezone, weekly hours), `calendar_exception` (date, kind HOLIDAY/SPECIAL_HOURS), `sla_policy` (agreement tier × priority × type → first_response_target, resolution_target, warning_pct), `sla_clock` (item, policy, kind FIRST_RESPONSE/RESOLUTION, started_at, target_at, paused_total, stopped_at, breached_at, breach_reason, status), `sla_pause` (clock, from, to, reason, triggered_by_state), `escalation_rule`, `escalation_event` (clock, rule, threshold, fired_at — unique (clock, rule, threshold)), `routing_rule`, `canned_reply`.

### requirements_backlog / development / qa / release / kb
* `requirement_detail` (problem_statement, business_value, rationale, stakeholders, user_story, acceptance_criteria JSON, score JSON + scoring_model_version, rank_key), `scoring_model`, `milestone`, `baseline` (R2) + `baseline_item(item, revision)`.
* `iteration`, `board` (column ↔ state mapping, WIP limits R2), `review_checklist_template/instance`, `scm_artifact_link` (item, kind COMMIT/MR/BUILD/PIPELINE, provider, url, external_id, status, received_at).
* `test_case_detail` (+ `test_case_revision`: steps JSON, expected, preconditions), `test_suite`, `test_run` (release/build ref, environment, status), `test_result` (run, case_revision, outcome PASS/FAIL/BLOCKED/SKIPPED, tester, executed_at, evidence attachments, defect_link), `gate_waiver` (release, requirement, approver, reason).
* `release_detail` (version, planned/actual dates, owner, status via workflow), `readiness_check_item` (kind COMPUTED/ATTESTED, status, evidence), `deployment` (release, environment, operator, started/finished, result, evidence, rollback_of, incident_link), `release_note` (release, tenant_id or PUBLIC, generated_body, approved_by, published_at).
* `kb_article` (type, category, visibility, target orgs/products, status via workflow), `kb_article_version` (immutable).

### notifications / integrations
`notification_template` (event, channel, audience CUSTOMER/STAFF, version, subject/body templates), `notification_preference`, `outbox_event` (aggregate, event_type, payload minimal, actor context, created_at, dispatched_at), `notification` (event, recipient, template_version, rendered_subject, rendered_body_hash, status, dedupe_key unique), `delivery_attempt` (notification, attempt_no, at, result, error_class), `webhook_subscription` (owner principal, scope, events, url, secret_current/secret_previous, active), `webhook_delivery`, `inbound_webhook_source` (provider, secret, mapping rules).

### search_reporting
`saved_query` (owner, name, ast JSON, ast_version, sharing scope), `report_definition`, `dashboard`, `dashboard_widget`, `metric_definition` (key, version, description, formula ref, calendar rule, approved_by), `export_job` (requester, query snapshot, format, status, row_count, file key, expires_at), `report_schedule` (definition, cron, timezone, recipients — users only, not free emails), `report_delivery` (schedule, recipient, evaluated_scope_hash, status).

### audit_compliance / administration
`audit_event` (see ADR-0013; monthly partitions), `security_event` (subset/stream), `config_bundle` (version, export JSON, imported_by), `import_job` (+ row errors), `retention_policy`, `legal_hold`, `anonymization_record`, `data_quality_run`, `maintenance_window` / `system_mode` (NORMAL/READ_ONLY).

## 3. Tenant ownership rules

| Category | tenant_id | Examples | Customer visibility |
|---|---|---|---|
| Customer-owned | NOT NULL, immutable | REQ/ENH/CR/INC/SR/DEF raised by or for a customer | Yes, subject to field/comment/attachment visibility |
| Internal | NULL, `ownership=INTERNAL` | TASK, TEST, RISK, REL, internal requirements | Never directly; only via generated customer-safe projections (release notes) |
| Tenant child | Copied from parent, composite FK | comments, attachments, field values, SLA clocks, approvals, revisions | Per visibility class |
| Tenant config | NOT NULL | contacts, service agreements, IdP connection, branding | Org admin only |
| Global config | none | types, workflows, fields, calendars, roles | Never exposed raw to customers |

## 4. Status label mapping (DM-07) — proposed defaults

| Internal state | Customer label |
|---|---|
| New, Triage | Submitted |
| Analysis, Impact Assessment | Under Review |
| Needs Clarification / Awaiting Customer | Awaiting Information |
| Pending Approval | Under Review (or "Awaiting Your Approval" when the pending step is a customer approver) |
| Approved, Ready, Planned | Planned |
| In Progress, Blocked, Code Review | In Progress |
| QA, Ready for Release | Testing |
| Deployed | Released |
| Verified, Resolved | Resolved |
| Closed | Closed |
| Rejected / Deferred | Rejected / Deferred |

The mapping is stored per workflow version and audited when changed.

## 5. Key constraints and indexes (initial)

* `work_item(tenant_id, status_state_id, deleted_at)`, `(tenant_id, assignee_id)`, `(queue_id, status_state_id)`, `(project_id, type_id)`, GIN on search vectors and `tags`, trigram on `title`.
* `field_value(field_definition_id, value_*)` partial indexes for queryable fields.
* Composite FKs `(work_item_id, tenant_id)` on children; `UNIQUE(display_key)`; `UNIQUE(escalation_event(clock_id, rule_id, threshold))`; `UNIQUE(notification.dedupe_key)`; `UNIQUE(automation_execution.idempotency_key)`.
* Check constraints: ownership ↔ tenant_id; `assignee_id IS NOT NULL OR queue_id IS NOT NULL` for active items (BR-02); closure requires resolution fields (enforced in service + deferred check).
* Triggers: forbid tenant_id update; forbid UPDATE/DELETE on `audit_event`, `approval_decision`, `transition_history`, `work_item_revision`, active `workflow_version`; link tenant rule.
