import { useState } from "react";
import { listWorkflows } from "../api/client";
import { formatDate, Notice, StatusChip, TierChip, useLoad } from "../components/ui";

const PAGE_SIZE = 20;
const STATUSES = ["RUNNING", "AWAITING_APPROVAL", "AWAITING_CLARIFICATION", "COMPLETED",
                  "REJECTED", "FAILED"];

interface Props {
  isReviewer: boolean; // reviewers get everyone's requests from the API, requesters their own
  onOpen: (workflowId: string) => void;
}

export default function RequestsPage({ isReviewer, onOpen }: Props) {
  const [status, setStatus] = useState("");
  const [offset, setOffset] = useState(0);
  const { data, loading, error, reload } = useLoad(
    () => listWorkflows(status, PAGE_SIZE, offset), [status, offset]
  );
  const items = data?.items ?? [];
  const total = data?.total ?? 0;

  return (
    <div className="card">
      <h2>{isReviewer ? "All requests" : "My requests"}</h2>

      <div className="toolbar">
        <select
          aria-label="Filter by status"
          value={status}
          onChange={(e) => { setStatus(e.target.value); setOffset(0); }}
        >
          <option value="">All statuses</option>
          {STATUSES.map((s) => <option key={s} value={s}>{s.replace(/_/g, " ")}</option>)}
        </select>
        <button className="btn" onClick={reload} disabled={loading}>Refresh</button>
      </div>

      <Notice
        loading={loading}
        error={error}
        onRetry={reload}
        empty={items.length === 0 && (status ? "No requests with this status." : "No requests yet.")}
      />

      {!loading && !error && items.length > 0 && (
        <>
          <table className="table">
            <thead>
              <tr>
                <th>Submitted</th><th>Vendor</th><th>Total (USD)</th><th>Status</th>
                <th>Tier</th><th>ERS</th><th></th>
              </tr>
            </thead>
            <tbody>
              {items.map((w) => (
                <tr key={w.workflow_id}>
                  <td>{formatDate(w.created_at)}</td>
                  <td>{w.vendor_name ?? "—"}</td>
                  <td>{w.total_usd ? `$${w.total_usd}` : "—"}</td>
                  <td><StatusChip status={w.status} /></td>
                  <td><TierChip tier={w.risk_tier} /></td>
                  <td>{w.ers === null ? "—" : `${Math.round(w.ers * 100)}%`}</td>
                  <td><button className="btn-link" onClick={() => onOpen(w.workflow_id)}>Open</button></td>
                </tr>
              ))}
            </tbody>
          </table>

          <div className="toolbar" style={{ marginTop: 16 }}>
            <button className="btn" disabled={offset === 0}
                    onClick={() => setOffset(Math.max(0, offset - PAGE_SIZE))}>← Newer</button>
            <span className="hint" style={{ margin: 0 }}>
              {offset + 1}–{offset + items.length} of {total}
            </span>
            <button className="btn" disabled={offset + PAGE_SIZE >= total}
                    onClick={() => setOffset(offset + PAGE_SIZE)}>Older →</button>
          </div>
        </>
      )}
    </div>
  );
}
