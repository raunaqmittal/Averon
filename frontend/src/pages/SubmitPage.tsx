import { useState } from "react";
import { errorMessage, submitWorkflow } from "../api/client";

// Demo scenarios for quick testing
const DEMOS = [
  {
    label: "✅ Tier 0 Auto-Approve",
    text: "Please order 4 Logitech mice at $95 each from CDW Corp. Cost center: IT-HARDWARE. Needed by next Friday.",
    dept: "IT",
  },
  {
    label: "⚠️ Tier 2 HITL (EuroMetric + PII)",
    text: "We need 20 EuroMetric SaaS seats at €450 each. This system handles employee PII data. Cost center: SAAS-EU.",
    dept: "HR",
  },
  {
    label: "❌ Multi-Fault Rejection",
    text: "Please approve a $3,200 monthly retainer with ShadowAI Labs for AI consulting. Cost center: RESEARCH-AI.",
    dept: "Engineering",
  },
];

interface Props {
  onSubmitted: (workflowId: string) => void;
}

export default function SubmitPage({ onSubmitted }: Props) {
  const [text, setText] = useState("");
  const [dept, setDept] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    if (!text.trim()) return;
    setLoading(true);
    setError(null);
    try {
      // A retry of the same form reuses its Idempotency-Key (see client.ts), so a
      // double click or a retry after a network error cannot create two requests.
      onSubmitted(await submitWorkflow(text, dept));
    } catch (err: unknown) {
      setError(errorMessage(err)); // includes the rate-limit message (429)
    } finally {
      setLoading(false);
    }
  }

  function loadDemo(d: typeof DEMOS[0]) {
    setText(d.text);
    setDept(d.dept);
  }

  return (
    <div>
      {/* Demo quick-load buttons */}
      <div style={{ marginBottom: 20 }}>
        <p style={{ fontSize: 13, color: "#6b7280", marginBottom: 8 }}>
          Quick-load a demo scenario:
        </p>
        <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
          {DEMOS.map((d) => (
            <button
              key={d.label}
              className="btn"
              style={{ background: "#e0e7ff", color: "#3730a3", fontSize: 12 }}
              onClick={() => loadDemo(d)}
            >
              {d.label}
            </button>
          ))}
        </div>
      </div>

      <div className="card">
        <h2>Submit Procurement Request</h2>
        <form onSubmit={handleSubmit}>
          <label>Request</label>
          <textarea
            value={text}
            onChange={(e) => setText(e.target.value)}
            placeholder="Describe your purchase request in plain English…"
            rows={5}
          />

          <label>Department (optional)</label>
          <input
            value={dept}
            onChange={(e) => setDept(e.target.value)}
            placeholder="e.g. IT, Finance, HR"
          />

          {error && <p className="error-msg">{error}</p>}

          <button className="btn btn-primary" type="submit" disabled={loading || !text.trim()}>
            {loading ? "Submitting…" : "Submit Request →"}
          </button>
        </form>
      </div>
    </div>
  );
}
