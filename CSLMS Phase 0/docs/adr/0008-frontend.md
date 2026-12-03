# ADR-0008 Frontend
**Status:** Proposed
## Decision
React 19.3 + TypeScript + Vite, with two build entry points: **portal** (customers) and **workspace** (staff). Both use a shared design system and an API client generated from OpenAPI.
Libraries, all MIT/Apache-2.0/ISC/OFL per npm registry 4 Nov 2026: react-router, @tanstack/react-query, @tanstack/react-table, react-hook-form, zod, react-aria-components (Apache-2.0), echarts (Apache-2.0), react-querybuilder, @dnd-kit, i18next, dompurify (MPL-2.0 OR Apache-2.0; we elect Apache-2.0), lucide-react (ISC), Inter via @fontsource (OFL-1.1).
**Excluded:** MUI X Pro/Premium (commercial license), AG Grid Enterprise (commercial), Highcharts (proprietary license), any icon/font CDN.
Testing: Vitest, Testing Library, Playwright (Apache-2.0), axe-core (MPL-2.0, test-time only).
## Rationale for split bundles
Customer browsers never download internal screens, route names or internal API client code. This reduces information disclosure (MP-15). It is not a security control: the server enforces everything.
## Note
TypeScript 7.x is now current. Toolchain compatibility (eslint, vite plugins) gets verified in Phase 1. If it lags, pin TS 6.x.
