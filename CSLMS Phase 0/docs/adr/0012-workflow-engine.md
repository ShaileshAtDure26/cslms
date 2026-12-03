# ADR-0012 Workflow engine
**Status:** Proposed
## Decision
In-house, metadata-driven engine in `workflow_engine`:
* `WorkflowDefinition` → `WorkflowVersion` (draft → active → retired; **immutable once active**) → `State` (with category: open/in-progress/waiting/done/cancelled, SLA pause flag, customer-visible label mapping) → `Transition` (from, to, allowed permissions/roles, conditions, required fields, validators, approval requirement, actions, notification events, reason required).
* Conditions, validators and actions are **named, registered Python callables with JSON-schema parameters** (e.g. `field_required`, `linked_item_in_state`, `approval_satisfied(policy)`, `impact_assessment_complete`, `create_task`, `start_sla_clock`, `emit_event`). There is no expression language and no `eval`. Admins compose; developers add new building blocks with tests.
* Work items are pinned to a `WorkflowVersion`. Moving items to a new version is an explicit, previewed, audited migration job that maps states.
* `transition(item, transition_id, principal, payload)` is the only way to change status: UI, API, bulk, import, automation and webhooks all call it. It runs in one transaction: lock item (`SELECT … FOR UPDATE`), check guards, apply, write `TransitionHistory` (actor, on_behalf_of, from, to, reason, revision_id, timestamp), audit, outbox.
* Approval integration: transitions flagged `requires_approval(policy)` are blocked until the APR module reports the policy satisfied **for the current revision**. The emergency transition is a separate transition with its own permission and mandatory follow-up action.
* Automation rules (WF-10): event + condition + action, with an execution log, idempotency key and retry budget. Loop protection: max chain depth.
* A validation tool checks definitions before activation (unreachable states, dead ends without done-category, missing approval policy references).
## Alternatives
Viewflow (core AGPL; PRO features commercial). django-fsm / django-fsm-2 (MIT; states in code, not admin-configurable). Camunda 7 CE (EOL) / Flowable (Apache-2.0, JVM, heavy). Rejected for fit and license-edition risk.
