# ADR-0002 Backend: Python + Django + Django REST Framework
**Status:** Proposed
## Context
Need mature ORM, migrations, auth, admin, security middleware and an API ecosystem. All must be FOSS.
## Decision
* Python 3.13 (or 3.14 once all deps confirm support, D-017). Django **6.1** now, **upgrading to the 6.2 LTS (expected April 2027) before production go-live**. Django REST Framework 3.18, drf-spectacular for OpenAPI.
* Registry check, 4 Nov 2026: Django 6.1.3 (BSD-3-Clause); DRF 3.18.3 (BSD-3-Clause); drf-spectacular 0.30.0 (BSD-3-Clause).
* Django support windows per endoflife.date: 5.2 LTS EOL 30 Apr 2028; 6.0 EOL 30 Apr 2027; 6.1 EOL 31 Dec 2027.
* WSGI (gunicorn, MIT). No async views needed initially.
## Consequences
+ Mature, well-understood. Security releases on a predictable schedule.
− The 6.1 → 6.2 LTS upgrade is a planned task in Phase 8. Alternative: start on 5.2 LTS and accept a shorter supported life after go-live (D-017).
− DRF compatibility with each Django minor must be confirmed at pin time.
## Alternatives
FastAPI + SQLAlchemy (MIT): more assembly needed for auth, admin and migrations. Rejected for this team profile.
