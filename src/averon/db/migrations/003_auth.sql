-- =============================================================================
-- Averon — Migration 003: authentication
--
-- Additive only, and safe to run more than once.
-- =============================================================================

-- API keys are looked up by their SHA-256 hash; no two users may share a key.
CREATE UNIQUE INDEX IF NOT EXISTS users_hashed_key_idx ON users (hashed_key);
