import { useCallback, useEffect, useState } from "react";
import {
  errorMessage, getWorkflowResult, getWorkflowStatus, getWorkflowTrace,
  type Trace, type WorkflowStatus,
} from "../api/client";
import { Progress } from "../components/Workspace";
import DecisionPacket from "../components/DecisionPacket";
import TraceView from "../components/TraceView";
import { StatusChip, TierChip } from "../components/ui";

interface Props {
  workflowId: string;
  isReviewer: boolean;
  onOpenInbox: () => void;
  demo: boolean;
  guide: boolean;
  usage: React.ReactNode;
}

/** One request: its status, and once it has stopped, its decision packet and trace. */
export default function StatusPage({ workflowId, isReviewer, onOpenInbox, demo, guide, usage }: Props) {
  const [info, setInfo] = useState<WorkflowStatus | null>(null);
  const [packet, setPacket] = useState<Record<string, unknown> | null>(null);
  const [trace, setTrace] = useState<Trace | null>(null);
  const [error, setError] = useState<string | null>(null);

  const refresh = useCallback(async () => {
    try {
      const current = await getWorkflowStatus(workflowId);
      if (current.status !== "RUNNING") {
        // Stopped (finished, paused or rejected): the packet may still be null while paused
        const [p, t] = await Promise.all([
          getWorkflowResult(workflowId), getWorkflowTrace(workflowId),
        ]);
        setPacket(p);
        setTrace(t);
      }
      setInfo(current);
      setError(null);
    } catch (err) {
      setError(errorMessage(err));
    }
  }, [workflowId]);

  useEffect(() => {
    refresh();
  }, [refresh]);

  // Poll ONLY while the agent is running. Every other status waits for a person
  // (or is final), so polling stops; the Refresh button checks again.
  const running = info?.status === "RUNNING";
  useEffect(() => {
    if (!running || error) return;
    const timer = setTimeout(refresh, 2500);
    return () => clearTimeout(timer);
  }, [running, error, info, refresh]);

  const status = info?.status;

  return (
    <div>
      <Progress step={!status || running || status === "AWAITING_CLARIFICATION" || status === "FAILED" ? 1 : 2}>
        {usage}
      </Progress>
      <div className="card" style={{ marginBottom: 20 }}>
        <div className="toolbar">
          <h2 style={{ margin: 0 }}>Request</h2>
          <button className="btn" onClick={refresh}>Refresh</button>
        </div>

        {!info && !error && <p className="spinner">Loading…</p>}
        {error && <p className="error-msg">{error}</p>}

        {info && (
          <>
            <div style={{ display: "flex", gap: 12, alignItems: "center", margin: "12px 0" }}>
              <StatusChip status={info.status} />
              <TierChip tier={info.risk_tier} />
            </div>
            <div className="field-row">
              <strong>Workflow ID: </strong>
              <span style={{ fontFamily: "monospace", fontSize: 12 }}>{workflowId}</span>
            </div>

            {info.risk_reasons.length > 0 && (
              <div style={{ marginTop: 12 }}>
                <strong style={{ fontSize: 13 }}>Risk Reasons:</strong>
                <ul style={{ marginTop: 6, paddingLeft: 20, fontSize: 13, color: "#6b7280" }}>
                  {info.risk_reasons.map((r, i) => <li key={i}>{r}</li>)}
                </ul>
              </div>
            )}

            {status === "RUNNING" && (
              <p className="hint" style={{ marginTop: 16 }}>
                Checking your request… {guide && "You can leave this page and return from your requests."}
              </p>
            )}
            {status === "AWAITING_APPROVAL" && (
              <p className="hint" style={{ marginTop: 16 }}>
                Waiting for a reviewer to approve or reject this request. No purchase order
                exists yet.{" "}
                {(isReviewer || demo) && (
                  <button className="btn-link" onClick={onOpenInbox}>
                    {isReviewer ? "Open the approval inbox" : "Choose a reviewer"}
                  </button>
                )}
              </p>
            )}
            {status === "AWAITING_CLARIFICATION" && (
              <p className="hint" style={{ marginTop: 16 }}>
                This request could not be processed because details are missing. Submit a new
                request that includes them.
              </p>
            )}
            {status === "FAILED" && trace?.failure_reason && (
              <p className="error-msg" style={{ marginTop: 16 }}>{trace.failure_reason}</p>
            )}
          </>
        )}
      </div>

      {packet && <DecisionPacket packet={packet} />}

      {trace && (
        <div className="card" style={{ marginTop: 20 }}>
          <TraceView trace={trace} />
        </div>
      )}
    </div>
  );
}
