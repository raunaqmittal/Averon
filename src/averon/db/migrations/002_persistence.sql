-- =============================================================================
-- Averon — Migration 002: persistence & auditability
--
-- Additive only, and safe to run more than once.
-- =============================================================================

-- Why a run failed (shown to operators; set by mark_failed / sync_run)
ALTER TABLE workflow_runs ADD COLUMN IF NOT EXISTS error TEXT;

-- PO numbers come from a sequence, so two purchase orders created at the same
-- moment can never get the same number (COUNT(*)+1 could).
CREATE SEQUENCE IF NOT EXISTS po_number_seq START 891;

-- One approval request per workflow, one tool record per plan step.
-- These make the "record what happened" writes safe to repeat.
CREATE UNIQUE INDEX IF NOT EXISTS approval_requests_workflow_uniq
    ON approval_requests (workflow_id);
CREATE UNIQUE INDEX IF NOT EXISTS tool_invocations_step_uniq
    ON tool_invocations (workflow_id, step_id);

-- audit_logs is append-only: rows can be inserted, never changed or deleted.
CREATE OR REPLACE FUNCTION audit_logs_append_only() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'audit_logs is append-only';
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS audit_logs_no_change ON audit_logs;
CREATE TRIGGER audit_logs_no_change
    BEFORE UPDATE OR DELETE ON audit_logs
    FOR EACH ROW EXECUTE FUNCTION audit_logs_append_only();
