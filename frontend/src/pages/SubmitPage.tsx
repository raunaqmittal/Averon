import { useEffect, useRef, useState } from "react";
import { pendingRequest, type Directory } from "../api/client";
import { Icon, type IconName } from "../components/Icon";
import { Banner, Detail, Dialog, Finding, Slip } from "../components/Workspace";

interface Example {
  icon: IconName; title: string; supplier: string; center: string;
  count: number; unit: number; item: string; text: string; currency?: "EUR";
}

const examples: Example[] = [
  {
    icon: "monitor", title: "Design team monitors", supplier: "Dell Technologies",
    center: "MARKETING", count: 3, unit: 400, item: "monitors",
    text: "Buy 3 monitors at $400 each from Dell Technologies for the design team. Cost center MARKETING.",
  },
  {
    icon: "mouse", title: "Wireless mice", supplier: "CDW Corp",
    center: "IT-HARDWARE", count: 4, unit: 95, item: "mice",
    text: "Order 4 wireless mice at $95 each from CDW Corp. Cost center IT-HARDWARE.",
  },
  {
    icon: "layers", title: "Analytics licenses", supplier: "EuroMetric",
    center: "SAAS-EU", count: 20, unit: 450, item: "seats", currency: "EUR",
    text: "Buy 20 analytics licenses from EuroMetric at €450 per seat. The software handles employee data. Cost center SAAS-EU.",
  },
  {
    icon: "building", title: "AI advisory retainer", supplier: "ShadowAI Labs",
    center: "RESEARCH-AI", count: 1, unit: 3200, item: "retainer",
    text: "Buy one advisory retainer at $3,200 from ShadowAI Labs. Cost center RESEARCH-AI.",
  },
];

function price(example: Example, unit = false) {
  return new Intl.NumberFormat("en-US", {
    style: "currency", currency: example.currency ?? "USD", minimumFractionDigits: unit ? 2 : 0,
  }).format(example.unit * (unit ? 1 : example.count));
}

/** Estimate for an unedited example. A custom request has no total until it is checked. */
export function Receipt({ text, label = "Example estimate" }: { text: string; label?: string }) {
  const example = examples.find(item => item.text === text);
  if (!example) return (
    <section className="slip empty">
      <div className="bar"><span>Purchase summary</span><Icon name="file" size={24} /></div>
      <h2>Awaiting details</h2>
      <p>Averon will check your custom request after you submit it. Include the quantity, unit price, currency, supplier and cost center.</p>
    </section>
  );
  return (
    <Slip label={label} icon={example.icon} amount={price(example)} currency={example.currency}
          line={`${example.count} ${example.item} × ${price(example, true)}`}>
      <Detail label="Supplier">{example.supplier}</Detail>
      <Detail label="Cost center">{example.center}</Detail>
      <Detail label="Unit price">{price(example, true)}</Detail>
    </Slip>
  );
}

export const draftKey = (staffId?: string) => "averon_draft_" + (staffId ?? "demo");

interface Props {
  staffId?: string;
  guide: boolean;
  hideGuide: () => void;
  onSubmit: (text: string, department: string) => void;
  busy: string;
  exhausted: boolean;
  canSubmit: boolean;
  onRequester: () => void;
  onHistory: () => void;
  notice: React.ReactNode;
  reuse: string;          // the text of an earlier request to correct and submit again
  onReused: () => void;
  directory: Directory | null;
  openDirectory: () => void;
  closeDirectory: () => void;
}

export default function SubmitPage(props: Props) {
  const storage = draftKey(props.staffId);
  const [draft, setDraft] = useState<{ text: string; department: string }>(() =>
    JSON.parse(sessionStorage.getItem(storage) ?? "null") ?? { text: examples[0].text, department: "" });
  const { text, department } = draft;
  const [showDepartment, setShowDepartment] = useState(!!department);
  const [error, setError] = useState("");
  const [modal, setModal] = useState<"all" | "replace" | "sample" | null>(null);
  const [replacement, setReplacement] = useState("");
  const editor = useRef<HTMLTextAreaElement>(null);
  const example = examples.find(item => item.text === text);
  const retry = pendingRequest()?.form === JSON.stringify([text, department]);

  function save(value: typeof draft) {
    setDraft(value);
    sessionStorage.setItem(storage, JSON.stringify(value));
    setError("");
  }

  function replace(value: string) {
    save({ text: value, department: "" });
    setModal(null);
    setShowDepartment(false);
    requestAnimationFrame(() => editor.current?.focus());
  }

  function choose(value: string) {
    if (value === text && value) {
      setModal(null);
      editor.current?.focus();
    } else if ((!example && text.trim()) || department || retry) {
      setReplacement(value);
      setModal("replace");
    } else replace(value);
  }

  /** Put a name where the cursor is, with spaces around it. */
  function insert(name: string) {
    const at = editor.current?.selectionEnd ?? text.length;
    const before = text.slice(0, at), after = text.slice(at);
    save({ ...draft, text: (before && !/\s$/.test(before) ? before + " " : before) + name
      + (after && !/^[\s.,]/.test(after) ? " " + after : after) });
    props.closeDirectory();
    requestAnimationFrame(() => editor.current?.focus());
  }

  // Asks before replacing an edited draft, like choosing an example does.
  useEffect(() => {
    if (!props.reuse) return;
    choose(props.reuse);
    props.onReused();
  }, [props.reuse]);

  function choices(all = false) {
    return <div className="choices">
      {examples.slice(0, all ? 4 : 3).map((item, i) => (
        <button className="choice" key={item.title} aria-pressed={item === example}
                disabled={!!props.busy} onClick={() => choose(item.text)}>
          <span className={`tile t${i}`}><Icon name={item.icon} size={20} /></span>
          <span className="item"><strong>{item.title}</strong><span>{item.supplier}</span></span>
          <span className="price">{price(item)}</span>
          <span className="chosen"><Icon name={item === example ? "circle" : "next"} size={17} /></span>
        </button>
      ))}
    </div>;
  }

  function submit(e: React.FormEvent) {
    e.preventDefault();
    if (props.busy) return;
    if (text.trim().length < 10) {
      setError("Describe your purchase in at least 10 characters.");
      editor.current?.focus();
    } else if (!props.canSubmit) props.onRequester();
    else props.onSubmit(text, department);
  }

  const close = () => setModal(null);
  const exhausted = props.exhausted && !retry;
  return <>
    <div className="intro">
      <div>
        <h1>What do you need to buy?</h1>
        <p>Averon’s AI procurement agent reads your request and finds relevant policies. See how supplier, budget and risk checks shape the decision.</p>
      </div>
      <button className="quiet" onClick={() => setModal("sample")}>
        <Icon name="file" size={16} />View a sample decision
      </button>
    </div>
    <div className="split home">
      <div id="compose">
        {props.notice}
        {exhausted ? (
          <Banner title="No new runs left" action={<button className="quiet" onClick={props.onHistory}>View requests</button>}>
            Your draft is saved. You can still review existing requests in this session.
          </Banner>
        ) : retry && !props.busy && !props.notice && (
          <Banner title="Submission unconfirmed">Retry this draft to recover the original request without creating a duplicate.</Banner>
        )}
        <form className="editor" onSubmit={submit}>
          <div className="bar">
            <label htmlFor="draft">Purchase details</label>
            <button className="link" type="button" disabled={!!props.busy} onClick={() => choose("")}>
              <Icon name="plus" size={15} />Start blank
            </button>
          </div>
          <textarea id="draft" ref={editor} value={text} onChange={e => save({ ...draft, text: e.target.value })}
            readOnly={!!props.busy} maxLength={4000} spellCheck={false} aria-invalid={!!error}
            aria-describedby={error ? "draft-error synthetic" : "synthetic"}
            placeholder="Describe what you need, who sells it and how much it costs." />
          {error && <p role="alert" id="draft-error" className="error-msg">{error}</p>}
          {(props.staffId || !example || showDepartment) &&
            <div className="department">
              <button type="button" className="link" disabled={!!props.busy} aria-expanded={showDepartment}
                      onClick={() => setShowDepartment(!showDepartment)}>
                <Icon name={showDepartment ? "down" : "plus"} size={14} />
                {showDepartment ? "Hide department" : department || "Add department"}
              </button>
              <button type="button" className="link" disabled={!!props.busy} onClick={props.openDirectory}>
                <Icon name="building" size={14} />Suppliers and cost centers
              </button>
              {showDepartment && <>
                <label htmlFor="dept">Department (optional)</label>
                <input id="dept" value={department} disabled={!!props.busy}
                       onChange={e => save({ ...draft, department: e.target.value })} />
              </>}
            </div>}
          <div className="send">
            <span id="synthetic"><Icon name="shield" size={16} />Use synthetic data only</span>
            <button className="primary" disabled={!!props.busy || exhausted} type="submit">
              {props.busy || (!props.canSubmit ? "Switch to Requester" : retry ? "Retry submission" : "Run purchase checks")}
              <Icon name="right" size={17} />
            </button>
          </div>
        </form>
        <section className="examples">
          <div className="bar">
            <h2>Editable examples</h2>
            <button className="link" disabled={!!props.busy} onClick={() => setModal("all")}>
              All examples<Icon name="next" size={14} />
            </button>
          </div>
          {choices()}
        </section>
      </div>
      <aside>
        <div id="estimate" aria-live="polite"><Receipt text={text} /></div>
        {props.guide && (
          <section className="onboard">
            <div className="bar">
              <h2>How the agent works</h2>
              <button onClick={props.hideGuide} aria-label="Hide guidance"><Icon name="close" size={16} /></button>
            </div>
            <Finding icon="pen" title="Describe one purchase">Edit the example or start blank.</Finding>
            <Finding icon="flow" title="Inspect the checks">See the calculations and policy evidence.</Finding>
            <Finding icon="user" title={props.staffId ? "Follow the decision" : "Try the reviewer role"}>
              {props.staffId ? "Track the outcome in your requests." : "Switch roles when approval is needed."}
            </Finding>
          </section>
        )}
      </aside>
    </div>
    {modal === "all" && <Dialog title="Editable examples" close={close}>
      <p>Choose a draft, then edit it freely. Checks only run when you submit.</p>
      {choices(true)}
      <button className="link" onClick={() => choose("")}>Start blank<Icon name="right" size={15} /></button>
    </Dialog>}
    {props.directory && <Dialog title="Suppliers and cost centers" close={props.closeDirectory}>
      <p>Choose a name to add it to your request where the cursor is.</p>
      <h3>Cost centers</h3>
      <div className="names">{props.directory.cost_centers.map(c =>
        <button key={c.code} className="quiet" title={c.department} onClick={() => insert(c.code)}>{c.code}</button>)}</div>
      <h3>Preferred suppliers</h3>
      <div className="names">{props.directory.suppliers.filter(s => s.status === "PREFERRED").map(s =>
        <button key={s.name} className="quiet" onClick={() => insert(s.name)}>{s.name}</button>)}</div>
      <h3>Approved suppliers · Always need a reviewer</h3>
      <div className="names">{props.directory.suppliers.filter(s => s.status !== "PREFERRED").map(s =>
        <button key={s.name} className="quiet" onClick={() => insert(s.name)}>{s.name}</button>)}</div>
    </Dialog>}
    {modal === "replace" && <Dialog title="Replace edited draft?" close={close}>
      <p>Your unsent changes will be cleared.</p>
      <div className="actions">
        <button className="quiet" onClick={close}>Cancel</button>
        <button className="primary" onClick={() => replace(replacement)}>Replace draft</button>
      </div>
    </Dialog>}
    {modal === "sample" && <Dialog title="Sample decision" close={close}>
      <p>This read-only illustration uses synthetic data. It consumes no runs and creates no order.</p>
      <Receipt text={examples[1].text} />
      <Finding icon="circle" title="Example outcome · Automatically approved">
        A small purchase from a preferred supplier can qualify if budget, policy and verification checks pass.
      </Finding>
      <Finding icon="flow" title="How the agent checks it">
        AI extracts the purchase and finds relevant rules. Code calculates the total and assigns risk. A second model checks the explanation against the evidence.
      </Finding>
    </Dialog>}
  </>;
}
