#!/bin/sh
# Runs once on first PostgreSQL start (docker-entrypoint-initdb.d) as the superuser.
# Creates the two-role model required by tenant isolation (spec §3.2, ADR-0005):
#   cslms_owner — owns schema objects, runs migrations
#   cslms_app   — runtime role: DML only, NOBYPASSRLS, not owner => RLS always applies
set -eu
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname postgres \
     -v owner_pw="$CSLMS_OWNER_PASSWORD" -v app_pw="$CSLMS_APP_PASSWORD" <<'SQL'
CREATE ROLE cslms_owner LOGIN PASSWORD :'owner_pw' NOSUPERUSER NOCREATEROLE;
CREATE ROLE cslms_app   LOGIN PASSWORD :'app_pw'   NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
CREATE DATABASE cslms OWNER cslms_owner;
\connect cslms
REVOKE ALL ON SCHEMA public FROM PUBLIC;
ALTER SCHEMA public OWNER TO cslms_owner;
GRANT USAGE ON SCHEMA public TO cslms_app;
CREATE EXTENSION IF NOT EXISTS pg_trgm;
CREATE EXTENSION IF NOT EXISTS citext;
SQL
