# CSLMS — License Register (Phase 0 draft)

**Verification levels used here, applied honestly:**

| Level | Meaning |
|---|---|
| **REG** | Licence and latest version read from the package registry (PyPI JSON API / `npm view`) on **4 Nov 2026** in this session. Registry metadata is author-declared. The Phase 1 licence gate re-checks the actual LICENSE files of the resolved versions, including transitive dependencies. |
| **WEB** | Confirmed against a web source in this session (cited in Sources). |
| **KNOWN** | Licence is long-stable and well known, but was **not re-verified in this session**: GitHub access for licence detection was unavailable here. Must be checked against the upstream LICENSE at the pinned version in Phase 1. |
| **N/A** | Not adopted. |

Transitive dependencies are **not** yet enumerated. That happens in Phase 1 from lockfiles via `cyclonedx-py`, `pip-licenses` and an npm licence checker, producing the SBOM. This register covers direct choices only.

## 1. Proposed licence policy (needs approval, D-003)

| Class | Licences | Rule |
|---|---|---|
| ✅ Allowed | MIT, BSD-2/3-Clause, Apache-2.0, ISC, PostgreSQL, PSF-2.0, Zlib, OFL-1.1 (fonts), CC0-1.0 / CC-BY-4.0 (data/docs) | Use freely; keep notices |
| ✅ Allowed w/ condition | LGPL-2.1/3.0, MPL-2.0, EPL-2.0 | Unmodified, dynamically used libraries; if modified, publish modifications to that file/library |
| ⚠️ Review | Unlicense | OSI-approved, but some legal teams treat as public-domain dedication with jurisdictional doubt (affects django-otp only — and we use allauth MFA instead, so likely not needed) |
| ⚠️ Separate-process only | GPL-2.0/3.0, AGPL-3.0 | Only as **unmodified, separately running, optional** services we do not link to or ship inside our image (ClamAV, Grafana, Garage, Forgejo, k6). Never inside the app image. |
| ❌ Disallowed | SSPL, BSL/BUSL, RSAL, Elastic License, Commons Clause, "Commercial", "SEE LICENSE IN" (proprietary), CC-BY-NC/ND, JSON License ("good not evil") | CI gate fails |

## 2. Backend (Python) — direct dependencies

| Component | Role | Proposed version | Licence | Level | Notes |
|---|---|---|---|---|---|
| CPython | Runtime | 3.13.x (3.14 if all deps support; D-017) | PSF-2.0 | KNOWN | |
| Django | Framework | 6.1.x → 6.2 LTS before go-live | BSD-3-Clause | REG (6.1.3) | LTS 5.2 EOL 2028-04-30 (WEB) |
| djangorestframework | API | 3.18.x | BSD-3-Clause | REG | Confirm Django 6.1 support in P1 |
| drf-spectacular | OpenAPI | 0.30.x | BSD-3-Clause | REG | |
| psycopg (3) | PostgreSQL driver | 3.3.x | **LGPL-3.0-only** | REG | Conditional class; unmodified; libpq is PostgreSQL licence |
| celery | Jobs | 5.6.x | BSD-3-Clause | REG | |
| kombu | Celery transport | 5.7.x | BSD-3-Clause | REG | |
| redis (py client) | Valkey client | 8.x | MIT | REG | Client licence is MIT (server licence is separate) |
| valkey (py client) | Alternative client | 6.2.x | MIT | REG | Optional |
| django-celery-beat | DB schedules | 2.9.x | BSD | REG | |
| django-celery-results | Results (optional) | 2.6.x | BSD | REG | Maybe unused |
| procrastinate | Fallback queue | 3.10.x | MIT | REG | Only if D-006 = alternative |
| django-allauth | Auth, MFA, OIDC, SAML | 65.x | MIT | REG | Bundles MFA (TOTP/WebAuthn) — no paid tier |
| python3-saml | SAML (via allauth) | 1.16.0 | MIT | REG | ⚠️ Last release 2023-10; depends on xmlsec (MIT) + libxmlsec1 (MIT). Maintenance risk R-09 |
| mozilla-django-oidc | Alt OIDC RP | 5.0.x | MPL-2.0 | REG | Only if allauth OIDC insufficient |
| argon2-cffi | Password hashing | 25.x | MIT | REG | |
| django-axes | Login throttling | 9.x | MIT | REG | Or in-house limiter |
| django-csp | CSP headers | 4.0 | BSD | REG | |
| django-cors-headers | CORS (likely unneeded—same origin) | 4.9 | MIT | REG | |
| django-filter | Filters | 26.x | BSD | REG | |
| django-pghistory / django-pgtrigger | Row history, triggers | 3.9 / 4.17 | BSD-3-Clause | REG | |
| django-storages + boto3 | Optional S3-compatible | 1.14 / 1.43 | BSD-3 / Apache-2.0 | REG | boto3 talks to FOSS S3-compatible stores; no AWS dependency |
| gunicorn | WSGI server | 26.x | MIT | REG | |
| structlog / django-structlog | Logging | 26.x / 11.x | MIT OR Apache-2.0 / MIT | REG | |
| prometheus-client / django-prometheus | Metrics | 0.26 / 2.5 | Apache-2.0 AND BSD-2-Clause / Apache-2.0 | REG | |
| nh3 | HTML sanitiser | 0.3.x | MIT | REG | Preferred over bleach (deprecated upstream) |
| markdown-it-py | Markdown | 4.x | MIT | REG | |
| python-magic (+ libmagic) | MIME sniffing | 0.4.27 | MIT (+ BSD-2) | REG (+KNOWN) | Old but stable |
| ClamAV client | Scan via clamd socket | in-house | – | – | `clamd`/`pyclamd` are LGPL and unmaintained (2014/2017) → write ~80-line client |
| python-dateutil, holidays, croniter | Calendars / schedules | 4.0 / 0.108 / 6.2 | BSD-3 / MIT / MIT | REG | `holidays` used only to *seed* calendars; calendars are editable data |
| icalendar | Calendar feed (R2) | 7.x | BSD-2-Clause | REG | |
| WeasyPrint | PDF (R2, optional) | 70.x | BSD | REG | System deps Pango (LGPL) |
| openpyxl | XLSX import (optional) | 3.1.x | MIT | REG | CSV/JSON are MVP formats |
| defusedxml | Safe XML (SAML, imports) | 0.7.1 | PSF | REG | |
| pydantic | AST/schema validation | 2.x | MIT | REG | |
| django-environ | Env config | 0.14 | MIT | REG | |

## 3. Backend test, quality and supply-chain tooling

| Component | Licence | Level | Notes |
|---|---|---|---|
| pytest / pytest-django / factory-boy | MIT / BSD / MIT | REG | |
| hypothesis | MPL-2.0 | REG | Property tests for SLA calendar; test-time only |
| ruff, mypy, django-stubs | MIT | REG | |
| import-linter | BSD-2-Clause | KNOWN | Module boundary contracts |
| bandit | Apache-2.0 | REG | SAST |
| pip-audit | Apache-2.0 | REG | Vulnerabilities (uses PyPI/OSV advisory data — needs network in CI only, not runtime) |
| pip-licenses | MIT | REG | |
| cyclonedx-bom (cyclonedx-py) | Apache-2.0 | REG | SBOM |
| Semgrep CE | LGPL-2.1 engine | KNOWN | ⚠️ Registry rules are under the restrictive "Semgrep Rules License" — **not adopted**; Bandit + custom rules instead |
| Secrets scanner | gitleaks (MIT) | KNOWN | trufflehog is AGPL-3.0 (CI-only tool would be OK under policy, but gitleaks is simpler) |
| Locust | MIT | KNOWN | Load testing (preferred over k6 AGPL) |

## 4. Frontend (npm) — direct dependencies

| Component | Version (latest) | Licence | Level | Notes |
|---|---|---|---|---|
| react / react-dom | 19.3.x | MIT | REG | |
| typescript | 7.0.x | Apache-2.0 | REG | Fall back to 6.x if toolchain lags |
| vite / @vitejs/plugin-react | 8.3 / 6.2 | MIT | REG | |
| react-router | 8.5 | MIT | REG | |
| @tanstack/react-query, @tanstack/react-table | 5.105 / 9.3 | MIT | REG | Headless table replaces commercial grids |
| react-hook-form, zod | 7.91 / 4.6 | MIT | REG | |
| react-aria-components | 1.22 | Apache-2.0 | REG | Accessible primitives |
| react-querybuilder | 8.26 | MIT | REG | Emits JSON → mapped to our AST |
| echarts / echarts-for-react | 6.1 / 3.0 | Apache-2.0 / MIT | REG | ECharts NOTICE file must be carried |
| @dnd-kit/core | 6.3 | MIT | REG | ⚠️ last publish 2024-12 — maintenance watch (R-10) |
| i18next / react-i18next | 26 / 17 | MIT | REG | |
| dompurify | 3.4 | MPL-2.0 OR Apache-2.0 | REG | Elect Apache-2.0 |
| date-fns / @date-fns/tz | 4.4 / 1.5 | MIT | REG | |
| lucide-react (icons) | 1.68 | ISC | REG | Some icons derived from Feather (MIT) |
| @fontsource/inter (font) | 5.3 | OFL-1.1 | REG | Self-hosted, no Google Fonts CDN |
| tailwindcss (optional styling) | 4.3 | MIT | REG | Or CSS modules — decided P1 |
| vitest, @testing-library/react, msw | 5.1 / 16.3 / 3.0 | MIT | REG | |
| @playwright/test | 1.64 | Apache-2.0 | REG | Browsers downloaded at CI time are under their own licences (Chromium BSD, Firefox MPL) |
| axe-core / @axe-core/playwright | 4.14 | MPL-2.0 | REG | Test-time |
| eslint, prettier | 10 / 3.9 | MIT | REG | |
| orval or openapi-typescript | 8.46 / 7.13 | MIT | REG | API client generation |
| Node.js (build only) | 24 LTS | MIT (+ bundled deps) | KNOWN | Not in runtime image |

## 5. Infrastructure and optional services

| Component | Role | Licence | Level | Status / notes |
|---|---|---|---|---|
| PostgreSQL 18 | Database | PostgreSQL License | KNOWN | Core |
| **Valkey 9** | Broker / cache | BSD-3-Clause | WEB (Linux Foundation; 9.0.4, May 2026) | Core |
| Redis server ≥ 7.4 | – | RSALv2 / SSPLv1 / (8.x: +AGPLv3) | WEB | **N/A — not adopted**; Valkey instead |
| Nginx | Reverse proxy | BSD-2-Clause | KNOWN | Core. Nginx Plus (commercial) not used |
| Caddy | Alt. proxy | Apache-2.0 | KNOWN | Alternative |
| Debian base images / `python:*-slim` | OS layer | Mixed DFSG-free (GPL, LGPL, BSD…) | KNOWN | Standard distro aggregation; SBOM from Syft lists per-package licences |
| Docker Engine (Moby) / Compose | Runtime | Apache-2.0 | KNOWN | **Docker Desktop not required** (commercial terms) |
| Podman / podman-compose | Runtime alt. | Apache-2.0 / GPL-2.0 | KNOWN | |
| pgBackRest | DB backup | MIT | KNOWN | |
| restic | File backup | BSD-2-Clause | KNOWN | |
| ClamAV | Malware scan (optional) | GPL-2.0 | KNOWN | Separate container, socket protocol only |
| Keycloak | Optional IdP | Apache-2.0 | KNOWN | Optional; never required |
| Mailpit | Dev mail catcher | MIT | KNOWN | Dev/test only |
| Postfix | Optional on-prem SMTP | IPL-1.0 / EPL-2.0 | KNOWN | Only if customer lacks SMTP |
| Apache Superset | Optional BI | Apache-2.0 | KNOWN | Optional |
| Prometheus / Alertmanager | Optional monitoring | Apache-2.0 | KNOWN | Optional |
| Grafana OSS / Loki | Optional dashboards/logs | AGPL-3.0 | KNOWN | Optional, separate, unmodified; never required |
| SeaweedFS | Optional object store | Apache-2.0 | KNOWN | Preferred S3-compatible option |
| Garage | Optional object store | AGPL-3.0 | KNOWN | Separate-process class |
| Ceph (RGW) | Optional object store | LGPL-2.1/3.0 (mixed) | KNOWN | Large deployments only |
| **MinIO** | – | AGPL-3.0 | WEB | **N/A — not adopted**: community edition in maintenance mode, source-only distribution since late 2025 |
| Forgejo | Optional SCM integration target | GPL-3.0-or-later (since v9; MIT before) | WEB | Integration only — we never ship it |
| Jenkins / Woodpecker CI | Optional CI integration target | MIT / Apache-2.0 | KNOWN | Integration only |
| Apache Tika | Optional attachment text extraction (R2) | Apache-2.0 | KNOWN | |
| Syft / Grype / Trivy | SBOM & image scanning (CI) | Apache-2.0 | KNOWN | Trivy DB downloads advisory data in CI only |

## 6. Explicitly rejected / flagged items

| Item | Reason |
|---|---|
| Redis ≥ 7.4 server, Elasticsearch, MongoDB | Source-available / SSPL / ELv2 options; replaced by Valkey, PostgreSQL FTS, PostgreSQL |
| MinIO | Maintenance mode, no official binaries/images |
| MUI X Data Grid Pro/Premium, AG Grid Enterprise, Highcharts | Commercial licences (npm metadata: "SEE LICENSE IN LICENSE", "Commercial", highcharts.com/license) |
| Viewflow PRO, Camunda Enterprise, Metabase Pro/Enterprise | Paid tiers carry the features we'd need |
| Docker Desktop | Commercial subscription for larger orgs |
| Semgrep registry rules | Non-OSI rules licence |
| Google Fonts / any CDN, Sentry SaaS, external analytics | Runtime network dependency / SaaS |
| `clamd` / `pyclamd` Python libs | Unmaintained; in-house client instead |
