# CSLMS: Customer and Software Lifecycle Management System

Self-hosted platform for customer intake, triage, requirements, change control, agile delivery, QA and releases, with strict multi-tenant isolation.

## Where to start

| You want to… | Read |
|---|---|
| Run it | [cslms/STARTUP_GUIDE.md](cslms/STARTUP_GUIDE.md) |
| Understand how it is built | [cslms/ARCHITECTURE.md](cslms/ARCHITECTURE.md) |
| Understand the business processes and request flows | [cslms/PROJECT_PROCESS.md](cslms/PROJECT_PROCESS.md) |
| Extend it (recipes, rules) | [cslms/docs/09-developer-guide.md](cslms/docs/09-developer-guide.md) |
| Run operations (backup, restore, Helm) | [cslms/README.md](cslms/README.md) |
| See what the Dec 2026 clean-up changed | [cslms/RESTRUCTURING_REPORT.md](cslms/RESTRUCTURING_REPORT.md) |

## Repository layout

```
cslms/                  the application: backend/ (FastAPI), frontend/ (React), deploy/ (Compose, Helm), docs/
docs/phase-0-design/    original Phase 0 design pack (historical; the Django proposal was superseded by FastAPI)
docs/specs/             functional scope document and master development prompt (.docx)
```
