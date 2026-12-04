-- CSLMS 0016 — Phase 9.1: per-user e-mail preferences by notification category ({"status": false, ...}).
ALTER TABLE users ADD COLUMN notification_prefs JSONB NOT NULL DEFAULT '{}';
