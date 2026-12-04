# ADR-0011 File storage and malware scanning
**Status:** Proposed
## Decision
* Storage abstraction (Django storage API). Default: private local volume. Optional S3-compatible FOSS store via django-storages + boto3 (both Apache/BSD).
* Candidate object stores: **SeaweedFS** (Apache-2.0), **Garage** (AGPL-3.0, used unmodified as a separate network service), **Ceph RGW** (LGPL). **MinIO is not adopted**: its Community Edition moved to maintenance mode and source-only distribution in late 2025.
* Keys are random UUIDs. The original filename is metadata only. Each file has SHA-256, size, detected MIME type, visibility, tenant_id, scan status and retention.
* Validation: size limit; MIME by magic bytes (python-magic → libmagic, BSD-2) checked against an allowlist; extension/MIME consistency. Active content (HTML/SVG) is downloaded as an attachment and never rendered inline.
* Scanning: optional **ClamAV** (GPL-2.0) clamd container, called over its socket protocol (INSTREAM) by a small in-house client. This avoids linking GPL code and the unmaintained `clamd`/`pyclamd` wrappers. Files stay `PENDING_SCAN` (not downloadable by customers) until clean, if scanning is enabled.
* Delivery: authorised endpoint → `X-Accel-Redirect` to an Nginx `internal` location. No presigned public URLs by default.
