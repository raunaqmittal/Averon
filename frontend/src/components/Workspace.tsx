import { createContext, Fragment, useContext, useLayoutEffect, useRef, type ReactNode } from "react";
import { Icon, type IconName } from "./Icon";

export function Dialog({ title, close, back, children, drawer }: {
  title: string; close: () => void; back?: () => void; children: ReactNode; drawer?: boolean;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  // Layout effect: it closes while the dialog is still on the page, so focus returns to
  // the button that opened it.
  useLayoutEffect(() => {
    const node = ref.current!;
    node.showModal();
    return () => node.close();
  }, []);
  return (
    <dialog ref={ref} className={drawer ? "drawer" : undefined} aria-labelledby="dialog-title" onCancel={close}
      onClick={e => {
        if (e.target !== e.currentTarget) return;
        const b = e.currentTarget.getBoundingClientRect();
        if (e.clientX < b.left || e.clientX > b.right || e.clientY < b.top || e.clientY > b.bottom) close();
      }}>
      <div className="bar">
        {back && <button className="back" aria-label="Back" onClick={back}><Icon name="back" size={19} /></button>}
        <h2 id="dialog-title">{title}</h2>
        <button aria-label="Close" onClick={close}><Icon name="close" size={19} /></button>
      </div>
      {children}
    </dialog>
  );
}

export function Choice({ children, onClick, disabled }: {
  children: ReactNode; onClick: () => void; disabled?: boolean;
}) {
  return <button className="dlgbtn" onClick={onClick} disabled={disabled}>
    {children}<Icon name="next" size={16} />
  </button>;
}

export function Banner({ title, children, action, pass }: {
  title: string; children?: ReactNode; action?: ReactNode; pass?: boolean;
}) {
  return <div role="status" className={`notice${pass ? " pass" : ""}`}>
    <Icon name={pass ? "circle" : "info"} size={19} />
    <div><strong>{title}</strong><p>{children}</p></div>
    {action}
  </div>;
}

export function Finding({ icon, title, children, warn }: {
  icon: IconName; title: string; children: ReactNode; warn?: boolean;
}) {
  return <div className={`finding${warn ? " caution" : ""}`}>
    <Icon name={icon} size={19} />
    <div><strong>{title}</strong><div className="text">{children}</div></div>
  </div>;
}

export function Progress({ step, children }: { step: number; children?: ReactNode }) {
  return <div className="progress">
    <div className="path" aria-label="Purchase progress">
      {["Request", "Checks", "Decision"].map((name, i) => (
        <Fragment key={name}>
          {i > 0 && <b />}
          <span className={step === i ? "now" : step > i ? "complete" : ""}
                aria-current={step === i ? "step" : undefined}>
            <i>{step > i ? <Icon name="check" size={14} /> : i + 1}</i>{name}
          </span>
        </Fragment>
      ))}
    </div>
    {children}
  </div>;
}

export function Detail({ label, children }: { label: string; children: ReactNode }) {
  return <div className="detail"><span>{label}</span><strong>{children}</strong></div>;
}

/** The perforated purchase summary. `children` are its Detail rows. */
export function Slip({ label, icon = "file", amount, currency = "USD", line, children }: {
  label: string; icon?: IconName; amount: string; currency?: string; line?: string; children: ReactNode;
}) {
  return <section className="slip">
    <div className="bar"><span>{label}</span><Icon name={icon} size={25} /></div>
    <div className="big"><strong>{amount}</strong><span>{currency}</span></div>
    {line && <p className="slipline">{line}</p>}
    <div className="tear" />
    <div className="slipdetail">{children}</div>
  </section>;
}

/** Two amounts side by side, for example the original and the proposed total. */
export function Comparison({ from, to }: Record<"from" | "to", { label: string; amount: string }>) {
  return <div className="compareline" aria-live="polite">
    <div><span>{from.label}</span><strong>{from.amount}</strong></div>
    <Icon name="right" size={20} />
    <div><span>{to.label}</span><strong>{to.amount}</strong></div>
  </div>;
}

// What every page needs from the shell: the guidance switch and the usage chip.
export const Shell = createContext<{ guide: boolean; hideGuide: () => void; usage: ReactNode }>(
  { guide: true, hideGuide: () => {}, usage: null });

/** Page title with the usage chip beside it. */
export function PageHead({ head, children }: { head: string; children: ReactNode }) {
  return <div className="simplebar">
    <div className="intro"><div><h1>{head}</h1><p>{children}</p></div></div>
    {useContext(Shell).usage}
  </div>;
}

/** Optional guidance. Hidden for the whole app when "Guide me" is off. */
export function Tip({ children }: { children: ReactNode }) {
  const { guide, hideGuide } = useContext(Shell);
  if (!guide) return null;
  return <div className="tip">
    <Icon name="guide" size={18} /><span>{children}</span>
    <button aria-label="Hide guidance" onClick={hideGuide}><Icon name="close" size={16} /></button>
  </div>;
}

export function Empty({ title, children, action }: {
  title: string; children: ReactNode; action?: ReactNode;
}) {
  return <div className="emptybox">
    <Icon name="inbox" size={27} /><h2>{title}</h2><p>{children}</p>{action}
  </div>;
}

export function Filters({ options, value, onChange }: {
  options: [string, string][]; value: string; onChange: (value: string) => void;
}) {
  return <div className="filters">
    {options.map(([key, label]) => (
      <button key={key} aria-pressed={value === key} onClick={() => onChange(key)}>{label}</button>
    ))}
  </div>;
}
