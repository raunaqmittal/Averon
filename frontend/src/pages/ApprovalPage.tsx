import { useState } from "react";
import { approveWorkflow, rejectWorkflow } from "../api/client";
import DecisionPacket from "../components/DecisionPacket";

interface Props {
  workflowId: string;
  onDone: () => void;
}

export default function ApprovalPage({ workflowId, onDone }: Props) {
  const [note, setNote] = useState("");
  const [editQty, setEditQty] = useState("");
  const [rejectReason, setRejectReason] = useState("");
  const [loading, setLoading] = useState(false);
  const [result, setResult] = useState<Record<string, unknown> | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function handleApprove() {
    setLoading(true);
    setError(null);
    try {
      const editedArgs: Record<string, unknown> = {};
      if (editQty.trim()) {
        const parsed = parseInt(editQty, 10);
        if (!isNaN(parsed) && parsed > 0) {
          editedArgs.quantity = parsed;
        }
      }

      const res = await approveWorkflow(
        workflowId,
        Object.keys(editedArgs).length > 0 ? editedArgs : undefined,
        note || undefined
      );
      setResult(res.final_packet);
      onDone();
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Approval failed");
    } finally {
      setLoading(false);
    }
  }

  async function handleReject() {
    if (!rejectReason.trim()) {
      setError("Please provide a rejection reason.");
      return;
    }
    setLoading(true);
    setError(null);
    try {
      const res = await rejectWorkflow(workflowId, rejectReason);
      setResult(res.final_packet);
      onDone();
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Rejection failed");
    } finally {
      setLoading(false);
    }
  }

  if (result) {
    return <DecisionPacket packet={result} />;
  }

  return (
    <div className="card">
      <h2>🔔 Approval Required</h2>
      <p style={{ color: "#6b7280", fontSize: 14, marginBottom: 20 }}>
        This request requires human review before the purchase order is created.
      </p>

      <div style={{ marginBottom: 20, padding: 16, background: "#fef3c7", borderRadius: 8 }}>
        <strong style={{ fontSize: 13 }}>Workflow ID:</strong>{" "}
        <span style={{ fontFamily: "monospace", fontSize: 12 }}>{workflowId}</span>
      </div>

      <label>Reviewer Note (optional)</label>
      <input
        value={note}
        onChange={(e) => setNote(e.target.value)}
        placeholder="Add a comment before approving…"
      />

      <label>Edit Approved Quantity (optional — e.g. reduce to 15 for Demo Scenario 2)</label>
      <input
        type="number"
        value={editQty}
        onChange={(e) => setEditQty(e.target.value)}
        placeholder="Override quantity (optional)"
        style={{ marginBottom: 16 }}
      />

      <div style={{ display: "flex", gap: 10, marginBottom: 24 }}>
        <button className="btn btn-success" onClick={handleApprove} disabled={loading}>
          {loading ? "Processing…" : editQty.trim() ? `✓ Approve with Edited Qty (${editQty})` : "✓ Approve"}
        </button>
      </div>

      <hr style={{ border: "none", borderTop: "1px solid #e5e7eb", marginBottom: 20 }} />

      <label>Rejection Reason (required to reject)</label>
      <input
        value={rejectReason}
        onChange={(e) => setRejectReason(e.target.value)}
        placeholder="Why is this request being rejected?"
      />

      <button className="btn btn-danger" onClick={handleReject} disabled={loading}>
        {loading ? "Processing…" : "✗ Reject"}
      </button>

      {error && <p className="error-msg" style={{ marginTop: 12 }}>{error}</p>}
    </div>
  );
}
