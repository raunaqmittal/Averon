import { useState } from "react";
import {
  approveWorkflow, errorMessage, getWorkflowTrace, rejectWorkflow, type PendingApproval,
} from "../api/client";
import TraceView from "../components/TraceView";
import { formatDate, Notice, TierChip, useLoad } from "../components/ui";

interface Props {
  item: PendingApproval; // the inbox entry being decided
  onDone: (workflowId: string) => void;
  onBack: () => void;
}

function Field({ label, value }: { label: string; value: React.ReactNode }) {
  return (
    <div className="field-row" style={{ display: "flex", gap: 8, marginBottom: 8 }}>
      <strong style={{ minWidth: 160 }}>{label}</strong>
      <span>{value ?? "—"}</span>
    </div>
  );
}

/** Reviewers only: see what is being bought and the checks that ran, then decide. */
export default function ApprovalPage({ item, onDone, onBack }: Props) {
  const [note, setNote] = useState("");
  const [editQty, setEditQty] = useState("");
  const [rejectReason, setRejectReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const trace = useLoad(() => getWorkflowTrace(item.workflow_id), [item.workflow_id]);

  const newQty = editQty.trim() === "" ? undefined : Number(editQty);
  const qtyInvalid = newQty !== undefined && !(newQty > 0);

  async function decide(action: () => Promise<void>) {
    setBusy(true);
    setError(null);
    try {
      await action();
      onDone(item.workflow_id);
    } catch (err) {
      setError(errorMessage(err)); // 403 (not allowed) and 409 (already decided) land here
    } finally {
      setBusy(false);
    }
  }

  function handleReject() {
    if (!rejectReason.trim()) {
      setError("Please provide a rejection reason.");
      return;
    }
    decide(() => rejectWorkflow(item.workflow_id, rejectReason));
  }

  return (
    <div className="card">
      <div className="toolbar">
        <h2 style={{ margin: 0 }}>🔔 Approval required</h2>
        <button className="btn" onClick={onBack}>← Back to inbox</button>
      </div>
      <p className="hint">
        No purchase order is created until this request is approved. Totals are always
        recalculated by the system.
      </p>

      <h3 className="section-title">Purchase</h3>
      <Field label="Item" value={item.item_description} />
      <Field label="Quantity" value={item.quantity} />
      <Field label="Unit price"
             value={item.unit_price === null ? null : `${item.currency ?? ""} ${item.unit_price}`} />
      <Field label="Total (USD)" value={item.amount_usd ? `$${item.amount_usd}` : null} />
      <Field label="Vendor" value={item.vendor_name} />
      <Field label="Cost center" value={item.cost_center} />
      <Field label="Risk tier" value={<TierChip tier={item.risk_tier} />} />
      <Field label="Needs approval from" value={item.required_role} />
      <Field label="Decision due" value={formatDate(item.expires_at)} />
      {item.risk_reasons.length > 0 && (
        <div className="field-row">
          <strong>Risk reasons</strong>
          <ul style={{ paddingLeft: 20, fontSize: 13, color: "#6b7280", marginTop: 4 }}>
            {item.risk_reasons.map((r, i) => <li key={i}>{r}</li>)}
          </ul>
        </div>
      )}

      <div style={{ margin: "20px 0" }}>
        <Notice loading={trace.loading} error={trace.error} onRetry={trace.reload} />
        {trace.data && <TraceView trace={trace.data} timeline={false} />}
      </div>

      <hr className="divider" />

      <label htmlFor="note">Reviewer note (optional)</label>
      <input id="note" value={note} onChange={(e) => setNote(e.target.value)}
             placeholder="Add a comment before approving…" />

      <label htmlFor="qty">Change the quantity (optional — every check is run again)</label>
      <input id="qty" type="number" min="0" step="any" value={editQty}
             onChange={(e) => setEditQty(e.target.value)}
             placeholder={item.quantity === null ? "New quantity" : `Currently ${item.quantity}`} />
      {qtyInvalid && <p className="error-msg">The quantity must be greater than zero.</p>}

      <button className="btn btn-success" disabled={busy || qtyInvalid}
              onClick={() => decide(() => approveWorkflow(item.workflow_id, newQty, note))}>
        {busy ? "Processing…" : newQty !== undefined ? `✓ Approve with quantity ${editQty}` : "✓ Approve"}
      </button>

      <hr className="divider" />

      <label htmlFor="reason">Rejection reason (required to reject)</label>
      <input id="reason" value={rejectReason} onChange={(e) => setRejectReason(e.target.value)}
             placeholder="Why is this request being rejected?" />
      <button className="btn btn-danger" onClick={handleReject} disabled={busy}>
        {busy ? "Processing…" : "✗ Reject"}
      </button>

      {error && <p className="error-msg" style={{ marginTop: 12 }}>{error}</p>}
    </div>
  );
}
