import { useState } from "react";
import { listDocuments, type PolicyDocument } from "../api/client";
import { Icon } from "../components/Icon";
import { Detail, Dialog, Empty, Filters, PageHead, Tip } from "../components/Workspace";
import { Notice, useLoad } from "../components/ui";

const active = (d: PolicyDocument) => d.status === "ACTIVE";
const Status = ({ doc }: { doc: PolicyDocument }) =>
  <span className={`state ${active(doc) ? "" : "pending"}`}>{active(doc) ? "Active" : "Superseded"}</span>;

/** The policy documents the agent retrieves from (metadata only). */
export default function PoliciesPage() {
  const { data, loading, error, reload } = useLoad(listDocuments, []);
  const [filter, setFilter] = useState("all");
  const [open, setOpen] = useState<PolicyDocument | null>(null);
  const documents = (data ?? []).filter(d => filter === "all" || active(d));

  return <>
    <PageHead head="Policies">
      Document versions the agent retrieves from. A decision cites the passages it matched.
    </PageHead>
    <Filters options={[["all", "All versions"], ["active", "Active only"]]} value={filter} onChange={setFilter} />
    <Notice loading={loading} error={error} onRetry={reload} />
    {!loading && !error && documents.length === 0 &&
      <Empty title="No policy documents">No policy documents have been ingested.</Empty>}
    {documents.length > 0 && (
      <div className="list">
        {documents.map(d => (
          <button className="entry docrow" key={`${d.doc_key}-${d.version}`} onClick={() => setOpen(d)}>
            <span className="tile"><Icon name="policy" size={19} /></span>
            <span className="item">
              <strong>{d.title}</strong>
              <span>{d.version} · Effective {d.effective_date ?? "date not recorded"}</span>
            </span>
            <Status doc={d} />
            <Icon name="next" size={16} />
          </button>
        ))}
      </div>
    )}
    <Tip>The catalog shows document details only. A cited passage is evidence for a request, and may cover more than the automated rules enforce.</Tip>

    {open && <Dialog title={open.title.endsWith(open.version) ? open.title : `${open.title} ${open.version}`} close={() => setOpen(null)}>
      <Detail label="Status"><Status doc={open} /></Detail>
      <Detail label="Effective">{open.effective_date ?? "Not recorded"}</Detail>
      <Detail label="Category">{open.doc_type.replace(/_/g, " ").toLowerCase()}</Detail>
      <Detail label="Indexed passages">{open.chunks}</Detail>
      <p>{active(open)
        ? "The agent searches this document and cites matching passages in a decision."
        : "A newer version replaces this document. Its thresholds should not decide a purchase."}</p>
    </Dialog>}
  </>;
}
