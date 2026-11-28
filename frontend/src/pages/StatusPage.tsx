import { useEffect, useState } from "react";
import { getWorkflowStatus, getWorkflowResult } from "../api/client";
import DecisionPacket from "../components/DecisionPacket";

interface Props {
  workflowId: string;
  onNeedsApproval: () => void;
}

export default function StatusPage({ workflowId, onNeedsApproval }: Props) {
  const [status, setStatus] = useState("RUNNING");
  const [riskTier, setRiskTier] = useState<string | null>(null);
  const [riskReasons, setRiskReasons] = useState<string[]>([]);
  const [packet, setPacket] = useState<Record<string, unknown> | null>(null);
  const [error, setError] = useState<string | null>(null);

  // Poll status every 2.5 seconds while running
  useEffect(() => {
    if (["COMPLETED", "REJECTED", "FAILED"].includes(status)) return;

    const id = setInterval(async () => {
      try {
        const s = await getWorkflowStatus(workflowId);
        setStatus(s.status);
        setRiskTier(s.risk_tier ?? null);
        setRiskReasons(s.risk_reasons ?? []);

        if (s.status === "AWAITING_APPROVAL") {
          clearInterval(id);
          onNeedsApproval();
          return;
        }

        if (["COMPLETED", "REJECTED", "FAILED"].includes(s.status)) {
          clearInterval(id);
          // Fetch the full packet
          const p = await getWorkflowResult(workflowId);
          if (p) setPacket(p);
        }
      } catch (err: unknown) {
        setError(err instanceof Error ? err.message : "Status check failed");
        clearInterval(id);
      }
    }, 2500);

    return () => clearInterval(id);
  }, [workflowId, status, onNeedsApproval]);

  function chipClass(s: string) {
    if (s === "COMPLETED") return "chip chip-approved";
    if (s === "REJECTED" || s === "FAILED") return "chip chip-rejected";
    if (s === "AWAITING_APPROVAL") return "chip chip-waiting";
    return "chip chip-running";
  }

  function tierChip(t: string | null) {
    if (!t) return null;
    const cls = t === "TIER_0" ? "chip-tier0" : t === "TIER_1" ? "chip-tier1" : "chip-tier2";
    return <span className={`chip ${cls}`}>{t.replace("_", " ")}</span>;
  }

  return (
    <div>
      <div className="card" style={{ marginBottom: 20 }}>
        <h2>Workflow Status</h2>
        <div className="field-row" style={{ display: "flex", gap: 12, alignItems: "center", marginBottom: 12 }}>
          <span className={chipClass(status)}>{status.replace(/_/g, " ")}</span>
          {riskTier && tierChip(riskTier)}
        </div>

        <div className="field-row">
          <strong>Workflow ID: </strong>
          <span style={{ fontFamily: "monospace", fontSize: 12 }}>{workflowId}</span>
        </div>

        {riskReasons.length > 0 && (
          <div style={{ marginTop: 12 }}>
            <strong style={{ fontSize: 13 }}>Risk Reasons:</strong>
            <ul style={{ marginTop: 6, paddingLeft: 20, fontSize: 13, color: "#6b7280" }}>
              {riskReasons.map((r, i) => <li key={i}>{r}</li>)}
            </ul>
          </div>
        )}

        {["RUNNING"].includes(status) && (
          <p style={{ marginTop: 16, color: "#6b7280", fontSize: 13 }}>
            ⏳ Agent is processing your request… (auto-refreshes every 2.5s)
          </p>
        )}

        {error && <p className="error-msg" style={{ marginTop: 12 }}>{error}</p>}
      </div>

      {packet && <DecisionPacket packet={packet} />}
    </div>
  );
}
