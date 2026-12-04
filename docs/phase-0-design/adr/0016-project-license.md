# ADR-0016 License for CSLMS's own code
**Status:** Proposed. Owner: sponsor + legal (D-002).
## Options
| Option | Effect |
|---|---|
| **Apache-2.0 (recommended)** | Permissive with explicit patent grant. Compatible with all dependencies in the register. Simplest for customers who self-host or modify. |
| MIT | Permissive, no patent clause. |
| AGPL-3.0 | Forces source availability for network users of modified versions. Protects against proprietary forks. Some customers' legal teams reject AGPL. |
| Internal/proprietary | Allowed (all deps permit it), but contradicts the "avoid lock-in / portability" objective if customers self-host. |
No `LICENSE` file is added until this is approved (Master Prompt).
