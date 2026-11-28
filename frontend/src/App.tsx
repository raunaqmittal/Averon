import { useState } from "react";
import SubmitPage from "./pages/SubmitPage";
import StatusPage from "./pages/StatusPage";
import ApprovalPage from "./pages/ApprovalPage";
import "./App.css";

type View = "submit" | "status" | "approval";

export default function App() {
  const [view, setView] = useState<View>("submit");
  const [workflowId, setWorkflowId] = useState<string | null>(null);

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
