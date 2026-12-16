// TraceView — what the system checked (tool steps) and, optionally, the audit timeline.
// The backend returns only allow-listed fields, so everything here is safe to show.
import type { Trace } from "../api/client";
import { formatDate } from "./ui";

/** {"status": "PREFERRED", "risk_level": "LOW"} → "status: PREFERRED · risk level: LOW" */
function describe(values: Record<string, unknown>): string {
  return Object.entries(values)
    .filter(([, value]) => value !== null && typeof value !== "object")
    .map(([name, value]) => `${name.replace(/_/g, " ")}: ${value}`)
    .join(" · ");
}

export default function TraceView({ trace, timeline = true }: { trace: Trace; timeline?: boolean }) {
  return (
    <div>
      <h3 className="section-title">Checks run by the system</h3>
      {trace.steps.length === 0 && <p className="empty-msg">No tool steps were run.</p>}
      {trace.steps.length > 0 && (
        <table className="table">
          <thead>
            <tr><th>Step</th><th>Result</th><th>Details</th></tr>
          </thead>
          <tbody>
            {trace.steps.map((step) => (
              <tr key={step.step_id}>
                <td data-label="Step">{step.tool_name.replace(/_/g, " ")}</td>
                <td data-label="Result">{step.status}</td>
                <td data-label="Details">{step.error ?? describe(step.result)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}

      {timeline && (
        <>
          <h3 className="section-title" style={{ marginTop: 20 }}>Timeline</h3>
          <table className="table events">
            <tbody>
              {trace.events.map((event, i) => (
                <tr key={i}>
                  <td style={{ whiteSpace: "nowrap" }}>{formatDate(event.at)}</td>
                  <td>{event.event.replace(/_/g, " ")}</td>
                  <td>{describe(event.details)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </>
      )}
    </div>
  );
}
