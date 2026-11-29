import { useState, useEffect } from "react";
import SubmitPage from "./pages/SubmitPage";
import StatusPage from "./pages/StatusPage";
import ApprovalPage from "./pages/ApprovalPage";
import { checkReady } from "./api/client";
import "./App.css";

type View = "submit" | "status" | "approval";

export default function App() {
  const [view, setView] = useState<View>("submit");
  const [workflowId, setWorkflowId] = useState<string | null>(null);

  // Render Free has a 15-minute idle sleep.
  // Poll /ready on first load so users see a friendly banner instead of an error.
  const [apiReady, setApiReady] = useState<boolean | null>(null);

  useEffect(() => {
    let tries = 0;
    const MAX_TRIES = 20; // 20 × 3s = 60s max wait

    async function poll() {
      const ready = await checkReady();
      if (ready) {
        setApiReady(true);
        return;
      }
      tries++;
      if (tries < MAX_TRIES) {
        setTimeout(poll, 3000);
      } else {
        setApiReady(false); // Gave up — still show app
      }
    }

    poll();
  }, []);

  function onSubmitted(id: string) {
    setWorkflowId(id);
    setView("status");
  }

  function onNeedsApproval() {
    setView("approval");
  }

  return (
    <div className="app">
      {/* Demo notice — Rule 10: free-tier Gemini trains on data */}
      <div className="demo-banner">
        🔒 Demo Mode — Synthetic Data Only. No real procurement data is submitted.
      </div>

      {/* Render cold-start warmup banner */}
      {apiReady === false && (
        <div className="warmup-banner">
          ⏳ Backend is waking up from sleep (Render Free). This takes ~30–60s.
          Please wait…
        </div>
      )}
      {apiReady === null && (
        <div className="warmup-banner">
          🔄 Connecting to Averon API…
        </div>
      )}

      <header className="app-header">
        <h1>⚡ Averon — ProcureGuard Ops</h1>
        <nav>
          <button onClick={() => setView("submit")} className={view === "submit" ? "active" : ""}>
            Submit Request
          </button>
          {workflowId && (
            <button onClick={() => setView("status")} className={view === "status" ? "active" : ""}>
              Status
            </button>
          )}
          {workflowId && (
            <button onClick={() => setView("approval")} className={view === "approval" ? "active" : ""}>
              Approval Queue
            </button>
          )}
        </nav>
      </header>

      <main className="app-main">
        {view === "submit" && <SubmitPage onSubmitted={onSubmitted} />}
        {view === "status" && workflowId && (
          <StatusPage workflowId={workflowId} onNeedsApproval={onNeedsApproval} />
        )}
        {view === "approval" && workflowId && (
          <ApprovalPage workflowId={workflowId} onDone={() => setView("status")} />
        )}
      </main>
    </div>
  );
}
