import { listPendingApprovals, type PendingApproval } from "../api/client";
import { formatDate, Notice, TierChip, useLoad } from "../components/ui";

interface Props {
  onReview: (item: PendingApproval) => void;
}

/** Reviewers only: the requests this reviewer is allowed to decide (the API filters them). */
export default function InboxPage({ onReview }: Props) {
  const { data, loading, error, reload } = useLoad(listPendingApprovals, []);
  const items = data ?? [];

  return (
    <div className="card">
      <h2>Approval inbox</h2>
      <div className="toolbar">
        <p className="hint" style={{ margin: 0 }}>
          Requests waiting for a decision that your role may make. Your own requests are not listed.
        </p>
        <button className="btn" onClick={reload} disabled={loading}>Refresh</button>
      </div>

      <Notice loading={loading} error={error} onRetry={reload}
              empty={items.length === 0 && "Nothing is waiting for your approval."} />

      {!loading && !error && items.length > 0 && (
        <table className="table">
          <thead>
            <tr>
              <th>Item</th><th>Vendor</th><th>Total (USD)</th><th>Tier</th>
              <th>Needs</th><th>Due</th><th></th>
            </tr>
          </thead>
          <tbody>
            {items.map((item) => (
              <tr key={item.workflow_id}>
                <td>{item.item_description ?? "—"}</td>
                <td>{item.vendor_name ?? "—"}</td>
                <td>{item.amount_usd ? `$${item.amount_usd}` : "—"}</td>
                <td><TierChip tier={item.risk_tier} /></td>
                <td>{item.required_role}</td>
                <td>{formatDate(item.expires_at)}</td>
                <td><button className="btn-link" onClick={() => onReview(item)}>Review</button></td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  );
}
