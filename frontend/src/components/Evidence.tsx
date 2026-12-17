// The evidence behind one request: checks, verification, policy passages and timeline.
import { listDocuments, type Evidence } from "../api/client";
import { Reliability, type Packet } from "./DecisionPacket";
import { Banner, Detail, Dialog, Finding } from "./Workspace";
import { useLoad } from "./ui";

const tabs = { checks: "Checks", verify: "Verification", sources: "Sources", timeline: "Timeline" };
export type EvidenceTab = keyof typeof tabs;

/** A stored passage without its Markdown marks. The words are not changed. */
export function plainPassage(text: string): string {
  const lines = text.split("\n").map(line => line.trim())
    .filter(line => line && !/^[-|:\s]+$/.test(line))                          // rules and table borders
    .map(line => line.startsWith("|") ? line.replace(/^\||\|$/g, "").split("|").map(c => c.trim()).join(" · ") : line)
    .map(line => line.replace(/\*\*/g, "").replace(/^#+\s*/, "").replace(/^- /, "• "));
  return lines.join("\n") + (text.length >= 300 ? "…" : "");                   // the API cuts at 300
}

/** "4 of 5 claims supported" */
export function support(evidence: Evidence | null): string {
  const report = evidence?.verification;
  if (!report) return "No verification report";
  if (!report.total_claims) return "No explanation could be checked";
  return `${report.supported_claims} of ${report.total_claims} claims supported`;
}

function Verification({ evidence, packet }: { evidence: Evidence; packet: Packet | null }) {
  const report = evidence.verification;
  if (!report) return <p>This request stopped before anything was verified.</p>;
  const unsupported = new Set(report.unsupported_claims);
  return <>
    <p>One AI model explains the purchase as short claims. A model from a different company checks each claim against the tool results and policy text. Rules, not AI, decide who must approve.</p>
    {evidence.claims.map((claim, i) => unsupported.has(claim)
      ? <Finding key={i} icon="info" title="Not confirmed" warn>{claim}</Finding>
      : <Finding key={i} icon="circle" title="Supported">{claim}</Finding>)}
    {report.flags.map(flag => <Banner key={flag} title="Check this">{flag}</Banner>)}
    <h3>Checked by code</h3>
    <Detail label="Total recalculated">{report.math_verified ? "Matches" : "Does not match"}</Detail>
    <Detail label="Budget covers the total">
      {report.budget_sufficient === null ? "Not checked" : report.budget_sufficient ? "Yes" : "No"}
    </Detail>
    <Detail label="Required details present">{report.schema_valid ? "Yes" : "No"}</Detail>
    {packet && <Reliability packet={packet} />}
  </>;
}

function Sources({ evidence }: { evidence: Evidence }) {
  const { data: documents } = useLoad(listDocuments, []);
  if (!evidence.policy_citations.length) return <p>No policy passage was used for this request.</p>;
  return <>
    <p>Passages the agent found relevant. A match is evidence for this request. It does not prove that every rule in the document was applied.</p>
    {evidence.policy_citations.map((c, i) => {
      const title = documents?.find(d => d.doc_key === c.doc_key && d.version === c.doc_version)?.title
        ?? c.doc_key.replace(/[-_]/g, " ");
      return <details key={i} open={i === 0} className="more">
        <summary>{title.endsWith(c.doc_version) ? title : `${title} ${c.doc_version}`}</summary>
        {c.section_heading && <p>{c.section_heading.replace(/^#+\s*/, "")}</p>}
        <blockquote>{plainPassage(c.excerpt)}</blockquote>
      </details>;
    })}
  </>;
}

export function EvidencePanel({ id, tab, setTab, close, load, packet, checks, timeline }: {
  id: string;
  tab: EvidenceTab;
  setTab: (tab: EvidenceTab) => void;
  close: () => void;
  load: { data: Evidence | null; error: string | null; reload: () => void };
  packet: Packet | null;
  checks: React.ReactNode;
  timeline: React.ReactNode;
}) {
  const { data: evidence, error, reload } = load;
  return <Dialog title={`Evidence · ${id.slice(0, 8)}`} close={close} drawer>
    <div className="evtabs">
      {(Object.keys(tabs) as EvidenceTab[]).map(key => (
        <button key={key} aria-pressed={tab === key} onClick={() => setTab(key)}>{tabs[key]}</button>
      ))}
    </div>
    <div className="inspect">
      {tab === "checks" ? checks
        : tab === "timeline" ? timeline
        : error ? <Banner title="Evidence unavailable" action={<button className="quiet" onClick={reload}>Try again</button>}>
            {error} The request status is not affected.</Banner>
        : !evidence ? <p role="status">Loading the evidence…</p>
        : tab === "verify" ? <Verification evidence={evidence} packet={packet} />
        : <Sources evidence={evidence} />}
    </div>
  </Dialog>;
}

export function HowItWorks({ close }: { close: () => void }) {
  return <Dialog title="How this works" close={close}>
    <Finding icon="pen" title="AI reads your request">It finds the supplier, quantity, price and cost center, and plans the checks.</Finding>
    <Finding icon="flow" title="Code does the numbers">The supplier and budget come from the database. Totals are calculated, never written by AI.</Finding>
    <Finding icon="shield" title="A second AI checks the first">It looks for proof of every claim. Anything it cannot confirm stops automatic approval.</Finding>
    <Finding icon="user" title="Rules decide who approves">Small purchases from preferred suppliers can pass. Everything else waits for a person.</Finding>
  </Dialog>;
}
