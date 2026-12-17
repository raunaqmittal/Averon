import { useEffect, useState } from "react";
import {
  ApiError, errorMessage, previewQuantity, type Preview, type Trace, type WorkflowStatus,
} from "../api/client";
import type { EvidenceTab } from "../components/Evidence";
import { Icon } from "../components/Icon";
import { Banner, Comparison, Detail, Dialog, Finding, Slip, Tip } from "../components/Workspace";
import { plainReasons, price, roleName, shortDate, usd } from "../components/ui";

export type Decision = "approve" | "reject";
const MAX_QUANTITY = 1_000_000;

interface Props {
  info: WorkflowStatus;
  trace: Trace | null;
  editsLeft: number | undefined; // demo only
  onDecide: (kind: Decision, quantity: number | undefined, note: string) => void;
  onStale: () => void;           // the request changed on the server: read it again
  back: React.ReactNode;
  inspect: (tab: EvidenceTab) => void;
  unconfirmed: number;           // claims the second model could not support
  flagged: boolean;              // the explanation contradicts the recorded checks
  children: React.ReactNode;     // shown when the saved activity cannot be loaded
}

/** For someone who may decide this request: try a quantity, then approve or reject. */
export default function ApprovalPage({ info, trace, editsLeft, onDecide, onStale, back, inspect, unconfirmed, flagged, children }: Props) {
  const { summary, workflow_id: id } = info;
  const { revision, required_role, due_at } = info.approval!;
  const original = summary.quantity ?? 0;
  const [text, setText] = useState(String(original));
  const [preview, setPreview] = useState<Preview | null>(null);
  const [failed, setFailed] = useState("");
  const [attempt, setAttempt] = useState(0);
  const [dialog, setDialog] = useState<Decision | null>(null);
  const [notes, setNotes] = useState({ approve: "", reject: "" }); // never mix the two
  const note = dialog ? notes[dialog] : "";
  const [noteError, setNoteError] = useState("");

  const quantity = Number(text);
  const whole = Number.isInteger(quantity) || !Number.isInteger(original);
  const valid = quantity > 0 && quantity <= MAX_QUANTITY && whole;
  const changed = quantity !== original;
  const ready = valid && preview?.proposed.quantity === quantity ? preview : null;
  const noEdits = changed && editsLeft === 0;
  const total = ready ? usd(ready.proposed.total_usd) : "…";

  // The server calculates every total. Approval stays locked until it has answered for
  // exactly the quantity on screen.
  useEffect(() => {
    if (!valid) return;
    let stale = false;
    setFailed("");
    const timer = setTimeout(async () => {
      try {
        const result = await previewQuantity(id, quantity, revision);
        if (!stale) setPreview(result);
      } catch (err) {
        if (stale) return;
        setFailed(errorMessage(err));
        if (err instanceof ApiError && err.status === 409) onStale();
      }
    }, 250);
    return () => { stale = true; clearTimeout(timer); };
  }, [id, quantity, valid, revision, attempt]);

  const change = (by: number) =>
    setText(String(Math.min(MAX_QUANTITY, Math.max(1, Math.floor(quantity || 0) + by))));

  function open(kind: Decision) {
    setNoteError("");
    setDialog(kind);
  }

  function confirm(e: React.FormEvent) {
    e.preventDefault();
    if (dialog === "reject" && !note.trim()) {
      setNoteError("Enter a reason before rejecting.");
      return;
    }
    setDialog(null);
    onDecide(dialog!, dialog === "approve" && changed ? quantity : undefined, note.trim());
  }

  const unit = price(summary.unit_price, summary.currency);
  const vendor = trace?.steps.find(s => s.tool_name === "lookup_vendor")?.result.status;
  const budget = trace?.steps.find(s => s.tool_name === "check_budget")?.result.available_usd;
  const warnings = ready?.warnings.map(text => <Banner key={text} title="Check before approving">{text}</Banner>);

  return <>
    <div className="split review">
      <div>
        <div className="bar">
          <h2>Purchase details</h2>
          <button className="quiet" onClick={() => inspect("checks")}><Icon name="layers" size={16} />Inspect evidence</button>
        </div>
        <div className="quantity">
          <div><strong>Quantity</strong><p>{unit} each</p></div>
          <div className="qtywrap">
            <button className="link" disabled={!changed} onClick={() => setText(String(original))}>Restore {original}</button>
            <div className="counter">
              <button aria-label="Decrease quantity" disabled={quantity <= 1} onClick={() => change(-1)}>
                <Icon name="minus" size={15} /></button>
              <input type="number" inputMode="numeric" aria-label="Proposed quantity" value={text}
                     aria-invalid={!valid} onChange={e => setText(e.target.value)} />
              <button aria-label="Increase quantity" disabled={quantity >= MAX_QUANTITY} onClick={() => change(1)}>
                <Icon name="plus" size={15} /></button>
            </div>
          </div>
        </div>
        {valid && <Comparison
          from={{ label: `Under review · ${original}`, amount: usd(summary.total_usd) }}
          to={{ label: `Proposed · ${quantity}`, amount: total }} />}
        <div className="flags">
          {!valid && <Banner title="Enter a whole quantity">Use 1 to 1,000,000 units.</Banner>}
          {failed && <Banner title="Total not confirmed" action={
            <button className="quiet" onClick={() => setAttempt(attempt + 1)}>Try again</button>
          }>{failed} Approval is locked until the total is calculated.</Banner>}
          {warnings}
          {(unconfirmed > 0 || flagged) && <Banner title="Part of the AI explanation is not confirmed" action={
            <button className="quiet" onClick={() => inspect("verify")}>See what</button>
          }>{unconfirmed > 0
            ? `${unconfirmed} ${unconfirmed === 1 ? "claim has" : "claims have"} no proof in the recorded evidence. Do not rely on ${unconfirmed === 1 ? "it" : "them"}.`
            : "It does not match the recorded checks."}</Banner>}
          {noEdits && <Banner title="No edit rechecks left">Restore the submitted quantity, or reject with a reason.</Banner>}
        </div>
        <section className="rule">
          <h2>{required_role === "MANAGER" ? "Why a manager?" : `Why ${roleName(required_role)}?`}</h2>
          <p>{plainReasons(info.risk_reasons) || "The risk rules require a reviewer."}</p>
        </section>
        <div className="findings">
          <Finding icon="building" title={summary.vendor_name ?? "Unknown supplier"}>
            {typeof vendor === "string" ? `${roleName(vendor)} supplier`
              : trace ? "Not found in the supplier registry" : "Supplier check not loaded"}
          </Finding>
          <Finding icon="wallet" title={typeof budget === "number" ? `${usd(budget)} available` : "Budget not confirmed"}>
            {summary.cost_center ?? "No cost center"} · Last budget check
          </Finding>
          <Finding icon="flow" title="Saved workflow activity">
            <button className="link" onClick={() => inspect("timeline")}>Open timeline<Icon name="next" size={14} /></button>
          </Finding>
          {children}
        </div>
      </div>
      <aside>
        <Slip label="Proposed amount" amount={total}
              line={`${valid ? quantity : "—"} × ${unit}${ready?.fx_rate && ready.fx_rate !== 1 ? ` · FX ${ready.fx_rate}` : ""}`}>
          <Detail label="Supplier">{summary.vendor_name ?? "—"}</Detail>
          <Detail label="Cost center">{summary.cost_center ?? "—"}</Detail>
          {changed && <Detail label="Under review">{usd(summary.total_usd)}</Detail>}
          <Detail label="Order">None yet</Detail>
        </Slip>
        <div className="actions decide">
          <button className="quiet danger" onClick={() => open("reject")}>Reject</button>
          <button className="primary" disabled={!ready || noEdits} onClick={() => open("approve")}>
            <Icon name="check" size={17} />Approve{ready && ` ${total}`}
          </button>
        </div>
        <p className="disclaimer"><Icon name="info" size={15} />
          <span>No order yet. {changed ? "An edited quantity is checked again." : "Approval starts the order step."} Decide by {shortDate(due_at)}.</span>
        </p>
        <Tip>Change the quantity to preview a new total. Nothing is recorded until you approve or reject.
          {editsLeft !== undefined && ` ${editsLeft} edit ${editsLeft === 1 ? "recheck" : "rechecks"} left.`}</Tip>
        {back}
      </aside>
    </div>

    {dialog && <Dialog title={dialog === "reject" ? "Reject request?" : `Approve ${total}?`} close={() => setDialog(null)}>
      <form onSubmit={confirm}>
        <p>{dialog === "reject"
          ? `This rejects the submitted request for ${usd(summary.total_usd)}. No order is created.${changed ? " Your quantity change is discarded." : ""}`
          : changed
            ? `You are changing the quantity from ${original} to ${quantity}. Every check runs again. A higher risk tier needs a new approval.`
            : "The order step checks the supplier and budget again, so an approved order can still fail."}</p>
        {dialog === "approve" && warnings}
        <label htmlFor="reviewer">{dialog === "reject" ? "Reason for rejection" : "Reviewer note (optional)"}</label>
        <textarea id="reviewer" rows={3} maxLength={1000} value={note} onChange={e => setNotes({ ...notes, [dialog]: e.target.value })}
                  aria-invalid={!!noteError} aria-describedby={noteError ? "reviewer-error" : undefined}
                  placeholder={dialog === "reject" ? "Tell the requester what needs to change" : "Explain your decision"} />
        {noteError && <p id="reviewer-error" role="alert" className="error-msg">{noteError}</p>}
        <div className="actions">
          <button type="button" className="quiet" onClick={() => setDialog(null)}>Cancel</button>
          <button type="submit" className="primary">{dialog === "reject" ? "Confirm rejection" : "Confirm approval"}</button>
        </div>
      </form>
    </Dialog>}
  </>;
}
