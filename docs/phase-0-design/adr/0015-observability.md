# ADR-0015 Observability
**Status:** Proposed
## Decision
Application-native first: structlog JSON logs with correlation IDs, `/healthz`, `/readyz`, Prometheus-format `/metrics` (prometheus-client, Apache-2.0 AND BSD-2-Clause) and an in-app operations page (queue depth, outbox lag, failed notifications, SLA job lag, last backup status).
Optional stack: Prometheus + Alertmanager (Apache-2.0). Grafana OSS is **AGPL-3.0**: optional, run unmodified as a separate service, and never required. Logs: stdout → journald/Docker logging. Loki is also AGPL-3.0 and optional.
