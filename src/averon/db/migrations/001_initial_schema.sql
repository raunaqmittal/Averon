-- =============================================================================
-- Averon — Initial Database Schema (Migration 001)
-- Database: Neon Serverless PostgreSQL 16 + pgvector
--
-- Run via: uv run python scripts/migrate.py
--
-- Table categories:
--   1. Application tables (users, workflow_runs, approval_requests, etc.)
--   2. RAG tables (knowledge_documents, document_chunks with halfvec)
--   3. Mock Enterprise ERP tables (budgets, vendors, purchase_orders)
--   4. Evaluation table (evaluation_runs)
--
-- LangGraph checkpointer tables (checkpoints, checkpoint_blobs, etc.) are
-- auto-created by AsyncPostgresSaver.setup() — do NOT define them here.
-- =============================================================================

-- ---------------------------------------------------------------------------
-- Extensions
-- ---------------------------------------------------------------------------
CREATE EXTENSION IF NOT EXISTS "uuid-ossp";
CREATE EXTENSION IF NOT EXISTS "vector";   -- pgvector; halfvec requires >=0.7.0

-- ---------------------------------------------------------------------------
-- 1. USERS — Authentication and RBAC
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS users (
    id              UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    email           TEXT NOT NULL,
    hashed_key      TEXT NOT NULL,
    role            TEXT NOT NULL CHECK (role IN ('REQUESTER', 'MANAGER', 'FINANCE', 'ADMIN')),
    department      TEXT,
    is_active       BOOLEAN NOT NULL DEFAULT TRUE,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE UNIQUE INDEX IF NOT EXISTS users_email_idx ON users (email);
CREATE INDEX IF NOT EXISTS users_role_idx ON users (role);

-- ---------------------------------------------------------------------------
-- 2. WORKFLOW RUNS — Master record per business request
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS workflow_runs (
    id                  UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    thread_id           TEXT NOT NULL,
    idempotency_key     TEXT NOT NULL,
    user_id             UUID REFERENCES users (id) ON DELETE SET NULL,
    raw_request         TEXT NOT NULL,
    status              TEXT NOT NULL DEFAULT 'RUNNING' CHECK (status IN (
                            'RUNNING', 'COMPLETED', 'AWAITING_APPROVAL',
                            'AWAITING_CLARIFICATION', 'REJECTED', 'ESCALATED', 'FAILED'
                        )),
    risk_tier           TEXT CHECK (risk_tier IN ('TIER_0', 'TIER_1', 'TIER_2')),
    extracted_json      JSONB,
    plan_json           JSONB,
    final_packet_json   JSONB,
    ers_score           NUMERIC(4, 3) CHECK (ers_score BETWEEN 0 AND 1),
    total_tokens        INTEGER,
    estimated_cost_usd  NUMERIC(10, 6),
    latency_ms          INTEGER,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE UNIQUE INDEX IF NOT EXISTS workflow_runs_thread_id_idx
    ON workflow_runs (thread_id);
CREATE UNIQUE INDEX IF NOT EXISTS workflow_runs_idempotency_key_idx
    ON workflow_runs (idempotency_key);
CREATE INDEX IF NOT EXISTS workflow_runs_status_created_idx
    ON workflow_runs (status, created_at DESC);
CREATE INDEX IF NOT EXISTS workflow_runs_user_id_idx
    ON workflow_runs (user_id);

-- ---------------------------------------------------------------------------
-- 3. TOOL INVOCATIONS — Granular audit log of every tool call
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS tool_invocations (
    id          UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    workflow_id UUID NOT NULL REFERENCES workflow_runs (id) ON DELETE CASCADE,
    step_id     TEXT,
    tool_name   TEXT NOT NULL,
    args_json   JSONB,
    result_json JSONB,
    status      TEXT NOT NULL CHECK (status IN ('SUCCESS', 'FAILED', 'DEGRADED', 'SKIPPED')),
    attempt_num INTEGER NOT NULL DEFAULT 1,
    latency_ms  INTEGER,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS tool_invocations_workflow_id_idx
    ON tool_invocations (workflow_id, created_at);

-- ---------------------------------------------------------------------------
-- 4. APPROVAL REQUESTS — Durable HITL gate records
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS approval_requests (
    id              UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    workflow_id     UUID NOT NULL REFERENCES workflow_runs (id) ON DELETE CASCADE,
    required_role   TEXT NOT NULL CHECK (required_role IN ('MANAGER', 'FINANCE', 'ADMIN')),
    action_name     TEXT NOT NULL,
    proposed_args   JSONB NOT NULL,
    risk_reasons    JSONB,
    status          TEXT NOT NULL DEFAULT 'PENDING' CHECK (status IN (
                        'PENDING', 'APPROVED', 'EDITED', 'REJECTED', 'EXPIRED'
                    )),
    reviewer_id     UUID REFERENCES users (id) ON DELETE SET NULL,
    edited_args     JSONB,
    reviewer_note   TEXT,
    expires_at      TIMESTAMPTZ NOT NULL,
    decided_at      TIMESTAMPTZ,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS approval_requests_status_expires_idx
    ON approval_requests (status, expires_at);
CREATE INDEX IF NOT EXISTS approval_requests_workflow_id_idx
    ON approval_requests (workflow_id);

-- ---------------------------------------------------------------------------
-- 5. AUDIT LOGS — Append-only immutable compliance trail
--    NEVER UPDATE OR DELETE rows from this table.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS audit_logs (
    id           BIGSERIAL PRIMARY KEY,
    workflow_id  UUID REFERENCES workflow_runs (id) ON DELETE SET NULL,
    actor_type   TEXT NOT NULL CHECK (actor_type IN ('USER', 'SYSTEM', 'AGENT', 'REVIEWER')),
    actor_id     TEXT,
    event_type   TEXT NOT NULL,
    payload_json JSONB,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS audit_logs_workflow_id_idx
    ON audit_logs (workflow_id, created_at);

-- ---------------------------------------------------------------------------
-- 6. KNOWLEDGE DOCUMENTS — Versioned enterprise policy registry
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS knowledge_documents (
    id              UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    doc_key         TEXT NOT NULL,
    title           TEXT NOT NULL,
    doc_type        TEXT NOT NULL CHECK (doc_type IN (
                        'POLICY', 'CHECKLIST', 'VENDOR_LIST', 'CAP_SCHEDULE', 'OTHER'
                    )),
    version         TEXT NOT NULL,
    status          TEXT NOT NULL DEFAULT 'ACTIVE' CHECK (status IN ('ACTIVE', 'SUPERSEDED', 'DRAFT')),
    effective_date  DATE,
    source_hash     TEXT,
    file_path       TEXT,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS knowledge_documents_doc_key_status_idx
    ON knowledge_documents (doc_key, status);
CREATE INDEX IF NOT EXISTS knowledge_documents_type_effective_idx
    ON knowledge_documents (doc_type, effective_date DESC);

-- ---------------------------------------------------------------------------
-- 7. DOCUMENT CHUNKS — Hybrid RAG store (vector + full-text)
--    halfvec(768): half-precision float16, halves storage vs vector(768)
--    Requires pgvector >= 0.7.0 (Neon ships 0.8.0+ on PG16)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS document_chunks (
    id              UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    document_id     UUID NOT NULL REFERENCES knowledge_documents (id) ON DELETE CASCADE,
    chunk_index     INTEGER NOT NULL,
    section_heading TEXT,
    page_num        INTEGER,
    content         TEXT NOT NULL,
    embedding       halfvec(768),
    -- tsvector generated column: auto-updated when content changes
    fts             tsvector GENERATED ALWAYS AS (to_tsvector('english', content)) STORED,
    metadata        JSONB,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS document_chunks_document_id_idx
    ON document_chunks (document_id, chunk_index);

-- Unique constraint: one chunk per (document, position) — required for ON CONFLICT upsert
CREATE UNIQUE INDEX IF NOT EXISTS document_chunks_doc_chunk_uniq
    ON document_chunks (document_id, chunk_index);

-- GIN index for full-text search (tsvector)
CREATE INDEX IF NOT EXISTS document_chunks_fts_idx
    ON document_chunks USING GIN (fts);

-- HNSW index for vector similarity search (halfvec cosine distance)
-- NOTE: Create AFTER loading initial data for best performance.
-- Uncomment and run as a separate step after Phase 1 ingestion.
-- CREATE INDEX document_chunks_embedding_hnsw_idx
--     ON document_chunks USING hnsw (embedding halfvec_cosine_ops)
--     WITH (m = 16, ef_construction = 64);

-- =============================================================================
-- MOCK ENTERPRISE ERP TABLES
-- Seed data populated by: uv run python scripts/seed_db.py
-- =============================================================================

-- ---------------------------------------------------------------------------
-- 8. ENTERPRISE BUDGETS — Department cost center budgets
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS enterprise_budgets (
    cost_center     TEXT PRIMARY KEY,
    fiscal_year     INTEGER NOT NULL DEFAULT EXTRACT(YEAR FROM NOW())::INTEGER,
    department      TEXT NOT NULL,
    allocated_usd   NUMERIC(12, 2) NOT NULL CHECK (allocated_usd > 0),
    spent_usd       NUMERIC(12, 2) NOT NULL DEFAULT 0 CHECK (spent_usd >= 0),
    reserved_usd    NUMERIC(12, 2) NOT NULL DEFAULT 0 CHECK (reserved_usd >= 0),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- ---------------------------------------------------------------------------
-- 9. ENTERPRISE VENDORS — Approved vendor registry
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS enterprise_vendors (
    vendor_id       TEXT PRIMARY KEY,
    name            TEXT NOT NULL,
    status          TEXT NOT NULL CHECK (status IN ('PREFERRED', 'APPROVED', 'UNAPPROVED', 'BLACKLISTED')),
    risk_level      TEXT NOT NULL DEFAULT 'LOW' CHECK (risk_level IN ('LOW', 'MEDIUM', 'HIGH')),
    soc2_verified   BOOLEAN NOT NULL DEFAULT FALSE,
    dpa_on_file     BOOLEAN NOT NULL DEFAULT FALSE,
    max_auto_usd    NUMERIC(10, 2),
    contact_email   TEXT,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- ---------------------------------------------------------------------------
-- 10. PURCHASE ORDERS — Idempotent PO records
--     UNIQUE(idempotency_key) prevents duplicate POs from LangGraph resume.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS purchase_orders (
    po_number       TEXT PRIMARY KEY,
    workflow_id     UUID REFERENCES workflow_runs (id) ON DELETE SET NULL,
    vendor_id       TEXT NOT NULL REFERENCES enterprise_vendors (vendor_id),
    cost_center     TEXT NOT NULL REFERENCES enterprise_budgets (cost_center),
    amount_usd      NUMERIC(12, 2) NOT NULL CHECK (amount_usd > 0),
    idempotency_key TEXT NOT NULL,
    status          TEXT NOT NULL DEFAULT 'PENDING' CHECK (status IN (
                        'PENDING', 'APPROVED', 'FULFILLED', 'CANCELLED'
                    )),
    description     TEXT,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT purchase_orders_idempotency_key_unique UNIQUE (idempotency_key)
);

CREATE INDEX IF NOT EXISTS purchase_orders_workflow_id_idx
    ON purchase_orders (workflow_id);
CREATE INDEX IF NOT EXISTS purchase_orders_vendor_id_idx
    ON purchase_orders (vendor_id);

-- ---------------------------------------------------------------------------
-- 11. EVALUATION RUNS — Benchmark and ablation experiment history
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS evaluation_runs (
    id               UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    git_sha          TEXT,
    experiment_tag   TEXT NOT NULL,
    metrics_json     JSONB NOT NULL,
    per_case_json    JSONB,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS evaluation_runs_tag_idx
    ON evaluation_runs (experiment_tag, created_at DESC);

