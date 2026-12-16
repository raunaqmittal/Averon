-- Nullable ownership keeps pre-existing staff workflows in the staff workspace.
CREATE TABLE IF NOT EXISTS demo_sessions (
    id uuid PRIMARY KEY,
    token_hash text UNIQUE,
    active_role text NOT NULL DEFAULT 'REQUESTER'
        CHECK (active_role IN ('REQUESTER','MANAGER','FINANCE')),
    generation integer NOT NULL DEFAULT 0,
    created_at timestamptz NOT NULL DEFAULT now(),
    expires_at timestamptz NOT NULL,
    revoked_at timestamptz,
    source_hash text NOT NULL,
    runs integer NOT NULL DEFAULT 0,
    edits integer NOT NULL DEFAULT 0
);

ALTER TABLE users ADD COLUMN IF NOT EXISTS demo_session_id uuid REFERENCES demo_sessions(id);
CREATE UNIQUE INDEX IF NOT EXISTS demo_actor_idx ON users(demo_session_id, role)
    WHERE demo_session_id IS NOT NULL;
ALTER TABLE workflow_runs ADD COLUMN IF NOT EXISTS demo_session_id uuid REFERENCES demo_sessions(id);
CREATE INDEX IF NOT EXISTS demo_runs_idx ON workflow_runs(demo_session_id, status);

CREATE TABLE IF NOT EXISTS demo_budgets (
    demo_session_id uuid NOT NULL REFERENCES demo_sessions(id),
    LIKE enterprise_budgets INCLUDING DEFAULTS INCLUDING CONSTRAINTS,
    PRIMARY KEY (demo_session_id, cost_center)
);

-- One charge per attempted provider request, including retries and failed calls.
CREATE TABLE IF NOT EXISTS demo_provider_usage (
    id bigserial PRIMARY KEY,
    workflow_id uuid NOT NULL REFERENCES workflow_runs(id),
    attempted_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    tokens integer NOT NULL CHECK (tokens > 0)
);
CREATE INDEX IF NOT EXISTS demo_usage_time_idx ON demo_provider_usage(attempted_at);
CREATE INDEX IF NOT EXISTS demo_usage_run_idx ON demo_provider_usage(workflow_id);
