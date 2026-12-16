import { listPendingApprovals, type PendingApproval } from "../api/client";
import { Icon } from "../components/Icon";
import { Empty, PageHead, Tip } from "../components/Workspace";
import { Notice, shortDate, State, usd, useLoad } from "../components/ui";

interface Props {
  role: string; // shown in the heading, e.g. "Manager"
  onReview: (item: PendingApproval) => void;
  roles: React.ReactNode; // demo only: buttons that switch reviewer
}

/** Reviewers only: the requests this reviewer is allowed to decide (the API filters them). */
export default function InboxPage({ role, onReview, roles }: Props) {
  const { data, loading, error, reload } = useLoad(listPendingApprovals, []);
  const items = data ?? [];

  return <>
    <PageHead head="Approval inbox">
      {role} · Only requests this role can decide appear here. Your own requests are not listed.
    </PageHead>
    <Notice loading={loading} error={error} onRetry={reload} />
    {!loading && !error && items.length === 0 && (
      <Empty title="You’re caught up"
             action={<button className="quiet" onClick={reload}>Refresh</button>}>
        There are no pending requests for this role.
      </Empty>
    )}
    {!loading && !error && items.length > 0 && (
      <div className="list">
        {items.map(item => (
          <button className="entry" key={item.workflow_id} onClick={() => onReview(item)}>
            <span className="tile"><Icon name="file" size={20} /></span>
            <span className="item">
              <strong>{item.item_description ?? item.vendor_name ?? "Purchase request"}</strong>
              <span>{item.vendor_name ?? "Unknown supplier"} · Decision due {shortDate(item.expires_at)}</span>
            </span>
            <span className="moment">{shortDate(item.requested_at)}</span>
            <State status="AWAITING_APPROVAL"
                   reviewer={item.required_role[0] + item.required_role.slice(1).toLowerCase()} />
            <strong className="value">{usd(item.amount_usd)}</strong>
            <Icon name="next" size={16} />
          </button>
        ))}
      </div>
    )}
    {roles}
    <Tip>Open a pending request to inspect the checks, then approve, change the quantity or reject. Switching roles does not approve a purchase.</Tip>
  </>;
}
