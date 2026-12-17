// What the system checked (tool steps) and the audit timeline.
// The backend returns only allow-listed fields, so everything here is safe to show.
import type { Trace, TraceStep } from "../api/client";
import { Icon } from "./Icon";
import { formatDate, price, roleName, tiers, usd } from "./ui";

const amount = (value: unknown) => usd(typeof value === "number" || typeof value === "string" ? value : null);

/** One step as [title, kind, description, passed]. */
function read(step: TraceStep, currency: string | null, total: number): [string, string, string, boolean] {
  const { args, result } = step;
  const failed = step.status === "FAILED" ? step.error ?? "This step failed." : "";
  switch (step.tool_name) {
    case "lookup_vendor": {
      const status = typeof result.status === "string" ? result.status : "";
      return ["Supplier lookup", "Registry",
        failed || (status ? `${result.name} · ${roleName(status)}` : "No matching supplier found."),
        status === "PREFERRED" || status === "APPROVED"];
    }
    case "check_budget": {
      const known = typeof result.available_usd === "number";
      return ["Budget check", "Budget",
        failed || (known ? `${result.cost_center} · ${amount(result.available_usd)} available` : "Cost center not found."),
        known && Number(result.available_usd) >= total];
    }
    case "get_fx_rate":
      return ["Exchange rate", step.status === "DEGRADED" ? "Fallback rate" : "Rate",
        failed || `1 ${args.from_currency} = ${result.rate} USD`, !failed];
    case "compute_total":
      return ["Purchase total", "Calculation",
        failed || `${args.quantity} × ${price(Number(args.unit_price), currency)}`
          + (args.fx_rate !== 1 ? ` × ${args.fx_rate}` : "") + ` = ${amount(result.grand_total_usd)}`, !failed];
    case "create_purchase_order":
      return ["Purchase order", "Order", failed || `${result.po_number} issued`, !failed];
    default:
      return [step.tool_name.replace(/_/g, " "), "Tool", failed || "Completed.", !failed];
  }
}

/** The recorded checks, ending with the risk rule that decided who must approve. */
export function Checks({ trace, currency, tier, reasons }: {
  trace: Trace; currency: string | null; tier: string | null; reasons: string[];
}) {
  const total = Number(trace.steps.find(s => s.tool_name === "compute_total")?.result.grand_total_usd ?? 0);
  const rows = trace.steps.map(step => read(step, currency, total));
  if (tier) rows.push([
    tier === "TIER_0" ? "Automatic approval" : `${tiers[tier]} review`, "Risk rules",
    reasons.join(". ") || "Preferred supplier, within the automatic limit and no blocking flags.",
    tier === "TIER_0",
  ]);
  if (!rows.length) return <p>No checks were recorded.</p>;
  return <ol className="trail">
    {rows.map(([title, kind, text, passed], i) => (
      <li key={i} className={passed ? "done" : "warn"}>
        <span className="node"><Icon name={passed ? "check" : "info"} size={14} /></span>
        <div>
          <div className="step"><strong>{title}</strong><span className="tag">{kind}</span></div>
          <p>{text}</p>
        </div>
      </li>
    ))}
  </ol>;
}

const events: Record<string, string> = {
  WORKFLOW_SUBMITTED: "Request received", TOOL_EXECUTED: "Check recorded",
  APPROVAL_REQUESTED: "Review requested", APPROVAL_DECIDED: "Reviewer decided",
  REQUEST_EDITED: "Quantity changed", BUDGET_RESERVED: "Budget reserved",
  PO_CREATED: "Purchase order created", WORKFLOW_COMPLETED: "Completed",
  WORKFLOW_REJECTED: "Rejected", WORKFLOW_FAILED: "Failed",
  WORKFLOW_AWAITING_APPROVAL: "Waiting for a reviewer",
  WORKFLOW_AWAITING_CLARIFICATION: "Waiting for details",
};

/** {"status": "PREFERRED", "risk_level": "LOW"} → "status: PREFERRED · risk level: LOW" */
function describe(values: Record<string, unknown>): string {
  return Object.entries(values)
    .filter(([, value]) => value !== null && typeof value !== "object")
    .map(([name, value]) => `${name.replace(/_/g, " ")}: ${value}`)
    .join(" · ");
}

export function Timeline({ trace }: { trace: Trace }) {
  return <details className="more">
    <summary>Workflow timeline · {trace.events.length} saved events</summary>
    <ol className="trail">
      {trace.events.map((event, i) => (
        <li key={i} className="done">
          <span className="node"><Icon name="check" size={13} /></span>
          <div>
            <div className="step">
              <strong>{events[event.event] ?? event.event.replace(/_/g, " ").toLowerCase()}</strong>
              <time>{formatDate(event.at)}</time>
            </div>
            <p>{describe(event.details)}</p>
          </div>
        </li>
      ))}
    </ol>
  </details>;
}
