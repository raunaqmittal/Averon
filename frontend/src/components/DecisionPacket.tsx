// DecisionPacket — displays the ProcurementDecisionPacket returned by the API

interface ERS {
  composite: number;
  s_ret: number;
  s_tool: number;
  s_det: number;
  s_ground: number;
  s_schema: number;
}

interface Packet {
  status: string;
  vendor_name?: string;
  item_description?: string;
  quantity?: number;
  unit_price?: number;
  currency?: string;
  total_usd?: number;
  cost_center?: string;
  risk_tier?: string;
  risk_reasons?: string[];
  approval_mode?: string;
  reviewer_note?: string;
  po_number?: string;
  ers?: ERS;
  degraded_tools?: string[];
  failed_tools?: string[];
  missing_fields?: string[];
  clarification_questions?: string[];
  created_at?: string;
  [key: string]: unknown;
}

interface Props {
  packet: Record<string, unknown>;
}

function Field({ label, value }: { label: string; value: unknown }) {
  if (value == null || value === "" || (Array.isArray(value) && value.length === 0)) return null;
  return (
    <div className="field-row" style={{ display: "flex", gap: 8, marginBottom: 8 }}>
      <strong style={{ minWidth: 160, fontSize: 13, color: "#374151" }}>{label}</strong>
      <span style={{ fontSize: 14, color: "#111827" }}>{String(value)}</span>
    </div>
  );
}

function ErsBar({ label, value }: { label: string; value: number }) {
  const pct = Math.round(value * 100);
  const color = pct >= 80 ? "#10b981" : pct >= 60 ? "#f59e0b" : "#ef4444";
  return (
    <div style={{ marginBottom: 8 }}>
      <div style={{ display: "flex", justifyContent: "space-between", fontSize: 12, marginBottom: 2 }}>
        <span style={{ color: "#6b7280" }}>{label}</span>
        <span style={{ fontWeight: 700, color }}>{pct}%</span>
      </div>
      <div className="ers-bar-bg">
        <div className="ers-bar" style={{ width: `${pct}%`, background: color }} />
      </div>
    </div>
  );
}

export default function DecisionPacket({ packet }: Props) {
  const p = packet as Packet;

  const statusClass = {
    COMPLETED: "chip-approved",
    REJECTED: "chip-rejected",
    FAILED: "chip-rejected",
    AWAITING_APPROVAL: "chip-waiting",
    AWAITING_CLARIFICATION: "chip-waiting",
  }[p.status] ?? "chip-running";

  const tierClass = {
    TIER_0: "chip-tier0",
    TIER_1: "chip-tier1",
    TIER_2: "chip-tier2",
  }[p.risk_tier ?? ""] ?? "";

  return (
    <div className="card">
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 20 }}>
        <h2 style={{ margin: 0 }}>Decision Packet</h2>
        <div style={{ display: "flex", gap: 8 }}>
          <span className={`chip ${statusClass}`}>{p.status.replace(/_/g, " ")}</span>
          {p.risk_tier && <span className={`chip ${tierClass}`}>{p.risk_tier?.replace("_", " ")}</span>}
        </div>
      </div>

      {/* Purchase details */}
      <section style={{ marginBottom: 20 }}>
        <h3 style={{ fontSize: 14, color: "#6b7280", marginBottom: 12, textTransform: "uppercase", letterSpacing: 1 }}>Purchase</h3>
        <Field label="Vendor" value={p.vendor_name} />
        <Field label="Item" value={p.item_description} />
        <Field label="Quantity" value={p.quantity} />
        <Field label="Unit Price" value={p.unit_price ? `${p.currency ?? "USD"} ${p.unit_price}` : null} />
        <Field label="Total (USD)" value={p.total_usd ? `$${p.total_usd.toFixed(2)}` : null} />
        <Field label="Cost Center" value={p.cost_center} />
      </section>

      {/* Clarification — shown only when the API returned something to clarify */}
      {((p.missing_fields ?? []).length > 0 || (p.clarification_questions ?? []).length > 0) && (
        <section style={{ marginBottom: 20, padding: 12, background: "#fef3c7", borderRadius: 8 }}>
          <Field label="Missing details"
                 value={(p.missing_fields ?? []).map((f) => f.replace(/_/g, " ")).join(", ")} />
          {(p.clarification_questions ?? []).length > 0 && (
            <ul style={{ paddingLeft: 20, fontSize: 13, color: "#374151" }}>
              {(p.clarification_questions ?? []).map((q, i) => <li key={i}>{q}</li>)}
            </ul>
          )}
        </section>
      )}

      {/* Decision */}
      <section style={{ marginBottom: 20 }}>
        <h3 style={{ fontSize: 14, color: "#6b7280", marginBottom: 12, textTransform: "uppercase", letterSpacing: 1 }}>Decision</h3>
        <Field label="Approval Mode" value={p.approval_mode?.replace(/_/g, " ")} />
        <Field label="PO Number" value={p.po_number} />
        <Field label="Reviewer Note" value={p.reviewer_note} />
        {(p.risk_reasons ?? []).length > 0 && (
          <div className="field-row">
            <strong style={{ fontSize: 13 }}>Risk Reasons</strong>
            <ul style={{ paddingLeft: 20, fontSize: 13, color: "#6b7280", marginTop: 4 }}>
              {(p.risk_reasons ?? []).map((r, i) => <li key={i}>{r}</li>)}
            </ul>
          </div>
        )}
      </section>

      {/* ERS */}
      {p.ers && (
        <section style={{ marginBottom: 20, padding: 16, background: "#f9fafb", borderRadius: 8 }}>
          <h3 style={{ fontSize: 14, color: "#6b7280", marginBottom: 12, textTransform: "uppercase", letterSpacing: 1 }}>
            Execution Reliability Score — {Math.round(p.ers.composite * 100)}%
          </h3>
          <ErsBar label="Retrieval (S_ret)" value={p.ers.s_ret} />
          <ErsBar label="Tool Success (S_tool)" value={p.ers.s_tool} />
          <ErsBar label="Deterministic (S_det)" value={p.ers.s_det} />
          <ErsBar label="Grounding (S_ground)" value={p.ers.s_ground} />
          <ErsBar label="Schema (S_schema)" value={p.ers.s_schema} />
        </section>
      )}

      {/* Issues */}
      {((p.failed_tools ?? []).length > 0 || (p.degraded_tools ?? []).length > 0) && (
        <section style={{ padding: 12, background: "#fff7ed", borderRadius: 8, fontSize: 13 }}>
          {(p.failed_tools ?? []).length > 0 && (
            <p><strong>Failed tools:</strong> {(p.failed_tools ?? []).join(", ")}</p>
          )}
          {(p.degraded_tools ?? []).length > 0 && (
            <p><strong>Degraded (fallback used):</strong> {(p.degraded_tools ?? []).join(", ")}</p>
          )}
        </section>
      )}

      {p.created_at && (
        <p style={{ marginTop: 16, fontSize: 11, color: "#9ca3af" }}>
          Generated at {new Date(p.created_at).toLocaleString()}
        </p>
      )}
    </div>
  );
}
