# ADR-0009 Search
**Status:** Proposed
## Decision
PostgreSQL full-text search (generated `tsvector` columns, GIN indexes, language config per deployment) and `pg_trgm` for similarity, duplicate detection and autocomplete. The search query is the *same SQL* as the scope filter, so authorisation and matching happen in one statement. Comment text is indexed in separate per-visibility documents, so a customer search can never match on internal-note text. Otherwise "result exists because of a hidden word" would leak.
Attachment content indexing is optional and deferred (R2). If added, it runs extraction in a worker, stores text per attachment with the same visibility, and adds Apache Tika (Apache-2.0) as an optional container.
## Alternatives
OpenSearch (Apache-2.0): post-filtering or document-level security duplication is a leak risk and adds a JVM cluster. Meilisearch: newer releases split community/enterprise editions, so the license boundary would need re-verification. Elasticsearch: license includes SSPL/ELv2. Rejected.
