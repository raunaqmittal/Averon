import { useCallback, useEffect, useRef, useState } from "react";
import {
  ApiError, approveWorkflow, errorMessage, getEvidence, getWorkflowResult, getWorkflowStatus, getWorkflowTrace,
  rejectWorkflow, type DemoRole, type Stage, type WorkflowStatus,
} from "../api/client";
import type { Packet } from "../components/DecisionPacket";
import { EvidencePanel, HowItWorks, support, type EvidenceTab } from "../components/Evidence";
import { Icon, Mark } from "../components/Icon";
import { Checks, Timeline } from "../components/TraceView";
import { Banner, Comparison, Detail, Finding, Progress, Slip, Tip } from "../components/Workspace";
import { plainReasons, price, roleName, shortDate, State, usd, useLoad } from "../components/ui";
import ApprovalPage, { type Decision } from "./ApprovalPage";
import { Receipt } from "./SubmitPage";

interface Props {
  workflowId: string;
  demo: boolean;
  isReviewer: boolean;
  editsLeft: number | undefined;
  usage: React.ReactNode;
  run: (label: string, action: () => Promise<void>) => Promise<void>; // locks the shell, reports limits
  onDecided: () => void;
  onRole: (role: DemoRole) => void;
  onReuse: (text: string) => void;
  onNew: () => void;
  onList: () => void;
}

// The steps of a first run, in order. The server says which one is running.
const steps: [Stage, string, string][] = [
  ["READ", "Reading your request", "AI finds the supplier, quantity, price and cost center."],
  ["PLAN", "Planning the checks", "AI chooses which checks this purchase needs."],
  ["POLICY", "Finding relevant policies", "The current purchasing policies are searched."],
  ["CHECKS", "Checking supplier, budget and total", "Code reads the records and calculates the total."],
  ["VERIFY", "Verifying the explanation", "A second AI model looks for proof of each claim."],
  ["DECIDE", "Applying the approval rules", "Rules decide whether a person must approve."],
];

function Elapsed({ from }: { from: number }) {
  const [start] = useState(() => Date.now() - from * 1000);
  const [now, setNow] = useState(Date.now);
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, []);
  return <time>{Math.max(0, Math.floor((now - start) / 1000))} s elapsed</time>;
}

/** What happened, in words. An approval is not the same as an order. */
function headline({ status, approval, decision, has_packet }: WorkflowStatus): string {
  switch (status) {
    case "RUNNING":
      return decision ? "Finalizing the decision" : "Checking your purchase";
    case "AWAITING_APPROVAL":
      return approval?.can_review ? "Review the purchase" : `${roleName(approval?.required_role)} review needed`;
    case "AWAITING_CLARIFICATION":
      return "Some details are missing";
    case "COMPLETED":
      return decision ? `Approved by ${roleName(decision.reviewer_role)}` : "Approved automatically";
    case "REJECTED":
      if (decision?.decision === "EXPIRED") return "Nobody decided in time";
      return decision?.decision === "REJECTED"
        ? `Rejected by ${roleName(decision.reviewer_role)}` : "Blocked by the purchase checks";
    default:
      return decision && has_packet ? "Approved, but no order was created" : "The workflow stopped";
  }
}

/** One request, from the first check to its outcome. The server decides which view applies. */
export default function StatusPage(props: Props) {
  const { workflowId, demo } = props;
  const [info, setInfo] = useState<WorkflowStatus | null>(null);
  const [error, setError] = useState("");
  const [sending, setSending] = useState(false);
  const [notice, setNotice] = useState<[string, string] | null>(null);
  const [tab, setTab] = useState<EvidenceTab | null>(null);
  const [about, setAbout] = useState(false);
  const latest = useRef(0);

  // Only the newest answer counts: a slow poll must not overwrite the result of a decision.
  const refresh = useCallback(async () => {
    const turn = ++latest.current;
    try {
      const current = await getWorkflowStatus(workflowId);
      if (turn === latest.current) { setInfo(current); setError(""); }
      return current;
    } catch (err) {
      if (turn === latest.current) setError(errorMessage(err));
      return null;
    }
  }, [workflowId]);

  useEffect(() => { void refresh(); }, [refresh]);

  // Poll while the agent runs, and slowly while a person must decide. Other states are final.
  const status = info?.status;
  const wait = status === "RUNNING" ? 2500 : status === "AWAITING_APPROVAL" ? 15000 : 0;
  useEffect(() => {
    if (!wait || error || sending) return;
    const check = () => { if (!document.hidden) void refresh(); };
    const timer = setInterval(check, wait);
    window.addEventListener("focus", check);
    return () => { clearInterval(timer); window.removeEventListener("focus", check); };
  }, [wait, error, sending, refresh]);

  // The packet and the activity load separately, so one failing never hides the other.
  const stopped = !!info && status !== "RUNNING";
  const version = [workflowId, status, info?.approval?.revision];
  const packetLoad = useLoad(async () =>
    info?.has_packet ? await getWorkflowResult(workflowId) as Packet | null : null, version);
  const traceLoad = useLoad(async () => stopped ? getWorkflowTrace(workflowId) : null, version);
  const evidenceLoad = useLoad(async () => stopped ? getEvidence(workflowId) : null, version);
  const evidence = evidenceLoad.loading || evidenceLoad.error ? null : evidenceLoad.data;
  const packet = info?.has_packet ? packetLoad.data : null;
  // Never show the activity of an earlier state, such as the checks from before an edit.
  const trace = stopped && !traceLoad.loading && !traceLoad.error ? traceLoad.data : null;

  function decide(kind: Decision, quantity: number | undefined, note: string) {
    const { revision } = info!.approval!;
    const label = kind === "reject" ? "Rejecting the request…"
      : quantity === undefined ? "Approving the request…" : "Checking the new quantity…";
    void props.run(label, async () => {
      setSending(true);
      setNotice(null);
      let failure: unknown = null;
      try {
        const done = kind === "reject"
          ? await rejectWorkflow(workflowId, note, revision)
          : await approveWorkflow(workflowId, quantity, note, revision);
        if (done.workflow_status === "AWAITING_APPROVAL") {
          setNotice(["Another approval is needed", "The new quantity raised the risk tier. No order exists yet."]);
        }
      } catch (err) {
        failure = err;
      }
      // Whatever the reply was, the recorded status is the truth.
      const now = await refresh();
      setSending(false);
      if (failure) {
        const code = failure instanceof ApiError ? failure.status : 0;
        if (code === 429) throw failure;   // the shell shows when to try again
        setNotice(
          code === 409 ? ["The request changed", errorMessage(failure)]
          : code && code < 500 ? ["Decision not accepted", errorMessage(failure)]
          : !now ? ["Decision not confirmed", "The connection dropped. Check the status before deciding again."]
          : now.approval?.revision === revision
            ? ["Decision not recorded", "The connection dropped before your decision was saved. You can try again."]
            : ["Decision received", "The connection dropped, but your decision reached the server."]);
      }
      props.onDecided();
    });
  }

  const back = demo && props.isReviewer && <div className="backrole">
    <button className="link" onClick={() => props.onRole("REQUESTER")}>Back to Requester<Icon name="right" size={15} /></button>
  </div>;
  const agent = <div className="bar">
    <h2 className="agenttitle"><Mark size={20} />Agent activity</h2>
    <button className="link" onClick={() => setAbout(true)}>How this works<Icon name="info" size={15} /></button>
  </div>;
  const inspect = <button className="quiet" onClick={() => setTab("checks")}><Icon name="layers" size={16} />Inspect evidence</button>;

  const activity = info && <>
    {traceLoad.error && <Banner title="Activity unavailable" action={
      <button className="quiet" onClick={traceLoad.reload}>Retry activity</button>
    }>{traceLoad.error} The request status is not affected.</Banner>}
    {trace && <Checks trace={trace} currency={info.summary.currency} tier={info.risk_tier} reasons={info.risk_reasons} />}
    {!trace && !traceLoad.error && <p role="status">Loading the recorded checks…</p>}
  </>;

  function running({ summary: s, request_text, running_for_s, decision, stage }: WorkflowStatus) {
    const deciding = sending || !!decision;
    const at = deciding || error ? -1 : steps.findIndex(([key]) => key === stage);
    return <div className="split">
      <div>
        {agent}
        <ol className="trail">
          <li className="done">
            <span className="node"><Icon name="check" size={14} /></span>
            <div><strong>{deciding ? "Decision sent" : "Request received"}</strong>
              <p>{deciding ? "Approving a request is separate from creating the order." : request_text}</p></div>
          </li>
          {at >= 0 ? steps.map(([key, name, text], i) => (
            <li key={key} className={i < at ? "done" : i === at ? "live" : "pending"}
                aria-current={i === at ? "step" : undefined}>
              <span className="node">{i < at && <Icon name="check" size={14} />}</span>
              <div>
                <div className="step"><strong>{name}</strong>{i === at && <Elapsed from={running_for_s ?? 0} />}</div>
                {i === at && <p>{text}</p>}
              </div>
            </li>
          )) : <li className={error ? "" : "live"}>
            <span className="node" />
            <div>
              <div className="step">
                <strong>{error ? "Waiting for confirmation" : deciding ? "Checking the final outcome" : "Waiting for the workflow result"}</strong>
                {!error && <Elapsed key={String(deciding)} from={running_for_s ?? 0} />}
              </div>
              <p>Averon checks the supplier, budget and policy evidence. Results appear when the workflow pauses or finishes.</p>
            </div>
          </li>}
        </ol>
        <Tip>You can leave this page and come back from your requests. Leaving does not stop the checks.</Tip>
      </div>
      <aside>{deciding
        ? <Slip label="Under review" amount={usd(s.total_usd)}>
            <Detail label="Supplier">{s.vendor_name ?? "—"}</Detail>
            <Detail label="Cost center">{s.cost_center ?? "—"}</Detail>
          </Slip>
        : <Receipt text={request_text ?? ""} label="Submitted estimate" />}</aside>
    </div>;
  }

  function waiting({ summary: s, approval }: WorkflowStatus) {
    const role = approval?.required_role;
    return <div className="split paused">
      <div>{agent}{activity}</div>
      <aside>
        <Slip label="Requested amount" amount={usd(s.total_usd)} line={`${s.quantity ?? "—"} × ${price(s.unit_price, s.currency)}`}>
          <Detail label="Supplier">{s.vendor_name ?? "—"}</Detail>
          <Detail label="Cost center">{s.cost_center ?? "—"}</Detail>
          <Detail label="Order">None yet</Detail>
        </Slip>
        <div className="nextbox">
          {demo && (role === "MANAGER" || role === "FINANCE") &&
            <button className="primary" onClick={() => props.onRole(role)}>Review as {roleName(role)}<Icon name="right" size={16} /></button>}
          {inspect}
        </div>
        <p className="disclaimer"><Icon name="info" size={15} /><span>
          No purchase order has been created.
          {!demo && ` It needs ${roleName(role)} approval from someone other than the requester.`}
          {approval && ` Decide by ${shortDate(approval.due_at)}.`}
        </span></p>
        {demo && <Tip>Switching roles opens this same request for review. You can change the quantity, approve or reject it.</Tip>}
        {back}
      </aside>
    </div>;
  }

  /** Ended without a decision: details are missing, or the run failed before saving one. */
  function incomplete({ request_text: text }: WorkflowStatus) {
    const clarify = status === "AWAITING_CLARIFICATION";
    const missing = (packet?.missing_fields ?? []).join(", ").replace(/_/g, " ");
    return <>
      <Banner title={clarify ? "Complete the missing details" : "No decision was saved"} action={text &&
        <button className="quiet" onClick={() => props.onReuse(text)}>{clarify ? "Complete details" : "Reopen draft"}</button>}>
        {clarify
          ? packet?.clarification_questions?.join(" ") || `Missing: ${missing || "required purchase details"}.`
          : `${trace?.failure_reason ?? "The run ended early."} No order was created.`}
      </Banner>
      {text && <p>{text}</p>}
      <Tip>Editing the draft is free. Submitting it creates a new request and keeps this one in your history.</Tip>
      <button className="link listlink" onClick={props.onList}>View requests<Icon name="next" size={14} /></button>
    </>;
  }

  function result({ summary: s, po_number, risk_reasons }: WorkflowStatus) {
    const ordered = status === "COMPLETED";
    const expired = info!.decision?.decision === "EXPIRED";
    const original = packet?.human_edited && packet.original_quantity != null ? usd(packet.original_total_usd ?? null) : "";
    return <div className="split packet">
      <div>
        <div className="bar"><h2>Decision packet</h2>{inspect}</div>
        <Banner pass={ordered} title={ordered ? `${usd(s.total_usd)} reserved from ${s.cost_center}` : "No order issued. No funds reserved."}>
          {ordered ? `Order ${po_number}`
            : status === "FAILED" ? trace?.failure_reason ?? "The order step did not complete."
            : expired ? "The time to approve this request passed, so it was rejected automatically. Submit it again if it is still needed."
            : packet?.reviewer_note || plainReasons(risk_reasons)}
        </Banner>
        {packetLoad.error && <Banner title="Decision details unavailable" action={
          <button className="quiet" onClick={packetLoad.reload}>Retry details</button>
        }>{packetLoad.error} The outcome above is confirmed.</Banner>}
        {original && <Comparison
          from={{ label: `Original · ${packet!.original_quantity}`, amount: original }}
          to={{ label: `Final · ${s.quantity}`, amount: usd(s.total_usd) }} />}
        {status !== "REJECTED" && packet?.reviewer_note && <p className="reviewnote">Reviewer note · {packet.reviewer_note}</p>}
        <div className="findings">
          {([
            ["verify", "shield", "Verification report", support(evidence)],
            ["sources", "policy", "Policy evidence",
              `${evidence?.policy_citations.length ?? 0} cited ${evidence?.policy_citations.length === 1 ? "passage" : "passages"}`],
            ["checks", "flow", "Recorded checks", `${trace?.steps.length ?? 0} steps`],
            ["timeline", "time", "Workflow timeline", `${trace?.events.length ?? 0} saved events`],
          ] as const).map(([key, icon, name, text]) => {
            const load = key === "verify" || key === "sources" ? evidenceLoad : traceLoad;
            return <Finding key={key} icon={icon} title={name}>
              <button className="link" onClick={() => setTab(key)}>
                {load.error ? "Unavailable. Open to retry" : load.loading ? "Loading…" : text}<Icon name="next" size={14} />
              </button>
            </Finding>;
          })}
        </div>
        <Tip>Open the verification report to see which statements a second AI model could confirm, then read the cited policy text.</Tip>
      </div>
      <aside>
        <Slip label={ordered ? "Order total" : status === "REJECTED" ? "Rejected amount" : "Requested amount"}
              amount={usd(s.total_usd)} line={`${s.quantity ?? "—"} × ${price(s.unit_price, s.currency)}`}>
          <Detail label="Supplier">{s.vendor_name ?? "—"}</Detail>
          <Detail label="Cost center">{s.cost_center ?? "—"}</Detail>
          {original && <Detail label="Originally requested">{original}</Detail>}
          <Detail label="Purchase order">{/* a demo number holds the whole request id: the full one is in the banner */
            po_number ? po_number.length > 20 ? po_number.slice(0, 13) + "…" : po_number : "None issued"}</Detail>
        </Slip>
        <div className="nextbox">
          <button className="primary" onClick={props.onNew}>Try another request<Icon name="right" size={16} /></button>
          <button className="quiet" onClick={props.onList}><Icon name="rows" size={16} />View requests</button>
        </div>
        {back}
      </aside>
    </div>;
  }

  const reviewing = !!info?.approval?.can_review;
  const step = sending || reviewing || info?.decision || status === "COMPLETED" || status === "REJECTED" ? 2 : 1;

  return <>
    <Progress step={step}>{props.usage}</Progress>
    <div className="intro" aria-live="polite">
      <div>
        <h1>{sending ? "Finalizing the decision" : info ? headline(info) : "Purchase request"}</h1>
        <p>{info?.summary.item_description ?? info?.summary.vendor_name ?? "Request"} · {workflowId.slice(0, 8)}</p>
      </div>
      {info && !sending && !error &&
        <State status={info.status} reviewer={info.approval && roleName(info.approval.required_role)} />}
    </div>
    {notice && <Banner title={notice[0]} action={
      <button className="quiet" onClick={() => setNotice(null)}>Dismiss</button>}>{notice[1]}</Banner>}
    {error && <Banner title={info ? "Status updates paused" : "Status unavailable"} action={
      <button className="quiet" onClick={() => void refresh()}>Retry status</button>}>
      {error} {info ? "The last known status is shown. Retrying checks this same request." : "Nothing was submitted again."}
    </Banner>}
    {!info && !error && <p role="status" className="spinner">Loading the request…</p>}
    {info && (
      sending || status === "RUNNING" ? running(info)
      : reviewing ? null
      : status === "AWAITING_APPROVAL" ? waiting(info)
      : status === "AWAITING_CLARIFICATION" || (!info.has_packet && !info.decision) || (status === "FAILED" && !info.has_packet)
        ? incomplete(info)
      : result(info))}
    {/* Hidden, not removed, while a decision is sent: if it is refused, the edits are still here. */}
    {reviewing && <div hidden={sending}>
      <ApprovalPage key={info!.approval!.revision} info={info!} trace={trace} editsLeft={props.editsLeft}
                    onDecide={decide} onStale={() => void refresh()} back={back} inspect={setTab}
                    unconfirmed={evidence?.verification?.unsupported_claims.length ?? 0}
                    flagged={evidence?.verification?.all_citations_valid === false}>
        {!trace && activity}
      </ApprovalPage>
    </div>}
    {tab && info && <EvidencePanel id={workflowId} tab={tab} setTab={setTab} close={() => setTab(null)}
      load={{ ...evidenceLoad, data: evidence }} packet={packet} checks={activity}
      timeline={trace ? <Timeline trace={trace} /> : activity} />}
    {about && <HowItWorks close={() => setAbout(false)} />}
  </>;
}
