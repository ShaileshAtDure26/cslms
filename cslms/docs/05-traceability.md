# CSLMS — Requirements Traceability (Release Candidate 1.0.0-rc1)

Status key: **V** = implemented and verified by an automated test · **I** = implemented, test pending · **S** = schema/foundation in place, module API in a later phase · **P2/P3/P4** = planned phase.

## 1. Security & isolation test suite (spec §9.1)

| Test ID | Code | Test | Status |
|---|---|---|---|
| SEC-T01 | `core/principal.get_ctx` | `test_sec_t01_unauthenticated` | V |
| SEC-T02 | `tickets/service.resolve`, RLS `tenant_isolation_policy` | `test_sec_t02_cross_tenant_get_is_404` | V |
| SEC-T03 | `tickets/service.search` (facets from the scoped statement) | `test_sec_t03_search_and_facets_are_tenant_scoped` | V |
| SEC-T05 | `core/sanitize.csv_safe` on every export cell (CSV + XLSX) | `test_sec_t05_csv_formula_injection_neutralised`, `test_sec_t05_export_formula_injection_end_to_end` | V |
| SEC-T06 | RLS `comments_isolation` + customer DTO | `test_sec_t06_internal_notes_never_reach_customer` | V |
| SEC-T07 | `attachments/router.download` (auth + scoped resolve), random storage keys, nothing web-served | `test_attachment_upload_download_and_isolation`, `test_internal_attachments_hidden_from_customers` | V |
| SEC-T08 | `extra="forbid"` DTOs | `test_sec_t08_mass_assignment_rejected` | V |
| SEC-T10 | `workflow/service.transition` | `test_sec_t10_workflow_jump_blocked` | V |
| SEC-T04/T09/T11–T15 | Not defined in spec (F-08) | — | Gap |

## 2. Functional requirements

| ID | Status | Evidence |
|---|---|---|
| AUTH-01/02/03 | V | RLS tests, `test_end_user_sees_only_own_manager_sees_org`, `test_scoped_staff_cannot_see_other_tenants`, `test_key_counters_do_not_leak_volume` |
| AUTH-04 / PORT-06 | V | `test_customer_projection_omits_technical_fields` |
| AUTH-06 | V | Manager-only close/reopen in `test_e2e_01…`, `test_rejection_publishes_customer_rationale` |
| PORT-01 | I/V | Login, lockout, MFA tests. OIDC federation P2 |
| PORT-02/03/04/05 | V (API) + UI | Ticket tests; portal SPA built and smoke-tested (render under CSP, API flows through nginx) |
| WF §4 matrix, WF-05, WF-06 | V | `test_workflow.py` (E2E-01, E2E-06, SoD, reopen window, duplicate, blocked) |
| TRI-02 | V | Triage guard |
| TRI-04 | V | `test_duplicate_requires_same_tenant_canonical` |
| TRI-01 | V | `test_triage_queue_order_scope_and_suggestion` |
| TRI-02 (suggestion) | V | `test_suggested_priority_matrix` |
| TRI-03 | V | `test_duplicate_suggestions_stay_in_tenant` (trigram + FTS; vector search optional, F-18) |
| TRI-05 | V | `test_escalations_fire_once_per_threshold` (50 % unassigned) |
| COM-01/02 | V | SEC-T06 test (explicit audience required) |
| COM-04 | V | `test_xss_neutralised_on_ingest`, `test_clean_text_strips_markup_keeps_text` |
| COM-03 | V | Attachment tests incl. type allow-list (`test_attachment_type_allowlist`) |
| REQ-01/02 | V | `test_requirement_risk_routes_to_ccb_and_is_internal` (spec, estimates, optimistic lock, analysis lock) |
| REQ-03 | V | `test_dependency_graph_and_tenant_rule` |
| REQ-04/05 | V | `test_risk_score_formula`, auto-route in `test_requirement_risk_routes_to_ccb…`, CCB-bypass guard in E2E-01 |
| CCB-01/02 | V | `test_ccb_decision_rules`, `test_ccb_vote_engine_conditional_approval_and_customer_notice`, `test_ccb_rejection_and_withdrawal` |
| CCB-03 | V | `test_ccb_freeze_window_blocks_decisive_approval` |
| CCB-04 | V | Vote immutability asserted in the vote-engine test; decisions audited |
| CCB-05 | V | `test_ccb_emergency_dual_signoff` |
| CCB-06 | V | Customer-manager notification asserted in the vote-engine test |
| DEV-01 | V | `test_sprint_board_burndown_velocity` (column↔status mapping, duplicate-mapping rejected); drag-and-drop verified in headless Chrome |
| DEV-02 | V | `test_hierarchy_rules` |
| DEV-03/04/05 | V | `test_github_webhooks_drive_dev04_dev05`, `test_gitlab_token_and_commit_links`, `test_ticket_key_extraction` |
| DEV-06 | V | `test_sprint_board_burndown_velocity`, `test_epic_progress_rollup` |
| QA-01/02/03/05 | V | `test_qa_repository_runs_and_auto_defect` |
| QA-04 | V | `test_ci_token_ingest_and_automated_verification` (JUnit, Cucumber, XXE rejected) |
| QA-06/07 | V | E2E-01, SoD test, automated-evidence verification |
| QA-08 | V | Regression run in `test_release_readiness_deploy_and_tenant_notes` |
| REL-01..05 | V | `test_release_readiness_deploy_and_tenant_notes` (blockers, approval, staging/prod deploy, archive integrity, immutability, tenant-filtered notes) |
| REP-01 | V (search/filters/key lookup) | SEC-T03 test |
| REP-06 | V | `limit ≤ 100` (schema), 5 s statement timeout (engine config) |
| SEC-07 audit | V | `test_audit_trail_is_append_only_and_verifiable` |
| SEC-10 | V | problem+json handlers. Generic 500 with correlation ID |
| NFR-01 | V | Compose stack built and exercised end to end; Helm chart linted and rendered |
| NFR-03 | V | `test_health_endpoints` |
| SLA-01 | V | `test_clocks_start_on_create…`, `test_first_response_stops_on_public_reply…`, `test_priority_change_recomputes_targets` |
| SLA-02 / E2E-10 | V | `test_sla_calendar.py` (Friday 16:55 + Monday holiday, DST, randomized inverse), `test_e2e_10_pause_on_waiting_and_resume_on_customer_reply` |
| SLA-03 | V | `test_escalations_fire_once_per_threshold` |
| NOT-01 / NOT-02 | V | `test_notifications_are_audience_scoped_and_idempotent`, `test_webhook_subscription_rules_signing_and_ssrf`; real SMTP delivery verified via Mailpit in Compose |
| PORT-04 stage filter | V | `test_customers_filter_by_stage_not_internal_status` |
| REP-02 | V | `test_dashboard_scoping` |
| REP-03 | V | `test_saved_searches_shared_within_tenant_only` |
| REP-04/05 | V | `test_sec_t05_export_formula_injection_end_to_end` |
| Brute-force / flood protection | V | `test_login_rate_limit` |

## 3. Spec gaps to close with the spec owner (F-08)

Referenced but undefined: `SLA-04`, `NOT-03/04`, `REP-07/08`, `DATA-01..07`, `INT-01..04`, `SEC-04/05/06/09`, `SEC-T04/T09/T11..T15`, `E2E-02..05/07..09/11/12`, `NFR-05/06/08..10/12`, `UX-03`.
