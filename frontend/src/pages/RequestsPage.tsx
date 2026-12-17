import { useState } from "react";
import { listWorkflows } from "../api/client";
import { Icon } from "../components/Icon";
import { Empty, Filters, PageHead, Tip } from "../components/Workspace";
import { Notice, shortDate, State, tiers, usd, useLoad } from "../components/ui";

const PAGE_SIZE = 20;
const FILTERS: [string, string][] = [
  ["", "All"], ["RUNNING", "Checking"], ["AWAITING_APPROVAL", "Needs review"],
  ["AWAITING_CLARIFICATION", "Needs details"], ["COMPLETED", "Ordered"],
  ["REJECTED", "Rejected"], ["FAILED", "Failed"],
];

interface Props {
  isReviewer: boolean; // staff reviewers get everyone's requests from the API
  onOpen: (workflowId: string) => void;
  onNew: () => void;
}

export default function RequestsPage({ isReviewer, onOpen, onNew }: Props) {
  const [status, setStatus] = useState("");
  const [offset, setOffset] = useState(0);
  const { data, loading, error, reload } = useLoad(
    () => listWorkflows(status, PAGE_SIZE, offset), [status, offset]
  );
  const items = data?.items ?? [];
  const total = data?.total ?? 0;

  return <>
    <PageHead head={isReviewer ? "All requests" : "My requests"}>
      {isReviewer ? "Every purchase request in the staff workspace." : "Purchases you submitted in this workspace."}
      {" "}Open a request to see its checks and outcome.
    </PageHead>
    <div className="bar toplist">
      <Filters options={FILTERS} value={status} onChange={value => { setStatus(value); setOffset(0); }} />
      <button className="primary" onClick={onNew}>New request<Icon name="right" size={16} /></button>
    </div>

    <Notice loading={loading} error={error} onRetry={reload} />
    {!loading && !error && items.length === 0 && (
      <Empty title={status ? "No matches" : "No requests yet"}
        action={status
          ? <button className="link" onClick={() => setStatus("")}>Show all<Icon name="next" size={14} /></button>
          : <button className="quiet" onClick={onNew}>Start a request</button>}>
        {status ? "Choose another filter or submit a request." : "Submit a purchase to see it checked here."}
      </Empty>
    )}

    {!loading && !error && items.length > 0 && <>
      <div className="list">
        {items.map(w => (
          <button className="entry" key={w.workflow_id} onClick={() => onOpen(w.workflow_id)}>
            <span className="tile"><Icon name="file" size={20} /></span>
            <span className="item">
              <strong>{w.item_description ?? w.vendor_name ?? "Purchase request"}</strong>
              <span>
                {w.workflow_id.slice(0, 8)}{w.item_description && w.vendor_name && ` · ${w.vendor_name}`}
                <span className="when"> · {shortDate(w.created_at)}</span>
              </span>
            </span>
            <span className="moment">{shortDate(w.created_at)}</span>
            <State status={w.status} reviewer={tiers[w.risk_tier ?? ""]} />
            <strong className="value">{usd(w.total_usd)}</strong>
            <Icon name="next" size={16} />
          </button>
        ))}
      </div>
      <div className="bar pager">
        <span>{offset + 1}–{offset + items.length} of {total}</span>
        <div>
          {offset > 0 &&
            <button className="quiet" onClick={() => setOffset(Math.max(0, offset - PAGE_SIZE))}>Newer</button>}
          {offset + PAGE_SIZE < total &&
            <button className="quiet" onClick={() => setOffset(offset + PAGE_SIZE)}>Older</button>}
          <button className="quiet" onClick={reload}>Refresh</button>
        </div>
      </div>
    </>}
    <Tip>A request waits here while a reviewer decides. Switching roles keeps this history.</Tip>
  </>;
}
