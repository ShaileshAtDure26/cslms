# ADR-0014 Packaging and deployment
**Status:** Proposed
## Decision
* OCI images built from official Debian-based images (`python:*-slim`, `node:*` for build stage only, `nginx`, `postgres`, `valkey/valkey`). Multi-stage, non-root, read-only root FS where possible, no secrets. Image SBOMs come from Syft (Apache-2.0) and vulnerability scans from Trivy or Grype (Apache-2.0).
* Runtime: Docker Engine (Moby, Apache-2.0) **or Podman (Apache-2.0)** with Compose files. **Docker Desktop is not required**: its licence is commercial for larger organisations. Development docs offer Podman or Docker Engine on Linux.
* Reverse proxy: **Nginx** (BSD-2-Clause) chosen for `X-Accel-Redirect`, `limit_req` and familiarity. Caddy (Apache-2.0) is a documented alternative.
* TLS: operator-provided certificates or an internal CA. ACME only where the host has internet. Offline operation is first-class (MP-01).
* Non-container: systemd unit files + install guide for Debian 13 (D-019).
* Backups: pgBackRest (MIT) for PostgreSQL (full/diff + WAL → PITR) and restic (BSD-2) for files and config. Both encrypt. Off-host repository. Restore drill script.
* Upgrades: expand/contract migrations, pre-upgrade backup gate, `manage.py migrate --plan` review, documented rollback (restore, or roll forward).
