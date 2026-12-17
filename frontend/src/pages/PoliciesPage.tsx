import { useState } from "react";
import { listDocuments, readDocument, type PolicyDocument } from "../api/client";
import { Icon } from "../components/Icon";
import { Banner, Detail, Dialog, Empty, Filters, PageHead, Tip } from "../components/Workspace";
import { Notice, useLoad } from "../components/ui";

const active = (d: PolicyDocument) => d.status === "ACTIVE";
const Status = ({ doc }: { doc: PolicyDocument }) =>
  <span className={`state ${active(doc) ? "" : "pending"}`}>{active(doc) ? "Active" : "Superseded"}</span>;

const name = (d: PolicyDocument) => d.title.endsWith(d.version) ? d.title : `${d.title} ${d.version}`;

/** One stored section: its heading, then paragraphs, lists and tables. The words are not changed. */
function Section({ text }: { text: string }) {
  const bold = (line: string) => line.replace(/`|^> ?/g, "").split("**")
    .map((part, i) => i % 2 ? <strong key={i}>{part}</strong> : part);
  const lines = text.split("\n").map(line => line.trim()).filter(line => line && !/^[-|:\s]+$/.test(line));
  const csv = lines[0].startsWith("vendor_id,");
  const isRow = (line: string) => csv || line.startsWith("|");
  const cells = (line: string) => csv ? line.split(", ") : line.slice(1, -1).split("|");

  return <section>
    {lines.map((line, i) => {
      if (isRow(line)) {
        if (i && isRow(lines[i - 1])) return null;      // drawn with the first row of its table
        const rest = lines.slice(i).findIndex(l => !isRow(l));
        const [head, ...rows] = lines.slice(i, rest < 0 ? undefined : i + rest).map(cells);
        return <div className="tablebox" key={i} tabIndex={0} role="group" aria-label="Table"><table>
          <thead><tr>{head.map((cell, c) => <th key={c}>{bold(cell.trim())}</th>)}</tr></thead>
          <tbody>{rows.map((row, r) => <tr key={r}>{row.map((cell, c) => <td key={c}>{bold(cell.trim())}</td>)}</tr>)}</tbody>
        </table></div>;
      }
      if (i === 0) return <h3 key={i}>{line}</h3>;
      if (line.startsWith("#")) return <h4 key={i}>{line.replace(/^#+\s*/, "")}</h4>;
      if (line.startsWith("- ")) return <p key={i} className="item">{bold(line.replace(/^- (\[ \] )?/, "• "))}</p>;
      return <p key={i}>{bold(line)}</p>;
    })}
  </section>;
}

function Viewer({ doc, back, close }: { doc: PolicyDocument; back: () => void; close: () => void }) {
  const { data, loading, error, reload } = useLoad(() => readDocument(doc), [doc]);
  return <Dialog title={name(doc)} back={back} close={close}>
    <div className="policytext">
      <Banner title="Sample policy for this demo">
        Written for Averon’s fictional company. In a real deployment, who can open policy documents would depend on the company’s access rules.
      </Banner>
      {!active(doc) && <Banner title="No longer in force">A newer version replaces this document.</Banner>}
      <Notice loading={loading} error={error} onRetry={reload} />
      {data?.map((text, i) => <Section key={i} text={text} />)}
    </div>
  </Dialog>;
}

/** The policy documents the agent retrieves from. */
export default function PoliciesPage() {
  const { data, loading, error, reload } = useLoad(listDocuments, []);
  const [filter, setFilter] = useState("all");
  const [open, setOpen] = useState<PolicyDocument | null>(null);
  const [reading, setReading] = useState(false);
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
    <Tip>Open a document to read its full text. A cited passage is evidence for a request, and may cover more than the automated rules enforce.</Tip>

    {open && reading && <Viewer doc={open} back={() => setReading(false)}
                                close={() => { setReading(false); setOpen(null); }} />}
    {open && !reading && <Dialog title={name(open)} close={() => setOpen(null)}>
      <Detail label="Status"><Status doc={open} /></Detail>
      <Detail label="Effective">{open.effective_date ?? "Not recorded"}</Detail>
      <Detail label="Category">{open.doc_type.replace(/_/g, " ").toLowerCase()}</Detail>
      <Detail label="Indexed passages">{open.chunks}</Detail>
      <p>{active(open)
        ? "The agent searches this document and cites matching passages in a decision."
        : "A newer version replaces this document. Its thresholds should not decide a purchase."}</p>
      <button className="primary" onClick={() => setReading(true)}><Icon name="policy" />View document</button>
    </Dialog>}
  </>;
}
