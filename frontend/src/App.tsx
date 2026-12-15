import { useEffect, useState } from "react";
import SubmitPage from "./pages/SubmitPage";
import StatusPage from "./pages/StatusPage";
import ApprovalPage from "./pages/ApprovalPage";
import SignInPage from "./pages/SignInPage";
import RequestsPage from "./pages/RequestsPage";
import InboxPage from "./pages/InboxPage";
import StatsPage from "./pages/StatsPage";
import PoliciesPage from "./pages/PoliciesPage";
import {
  checkReady, clearKey, errorMessage, getKey, probeRole, setUnauthorizedHandler,
  type PendingApproval, type Role,
} from "./api/client";
import "./App.css";

type View = "submit" | "requests" | "detail" | "inbox" | "decision" | "stats" | "policies";

export default function App() {
  const [role, setRole] = useState<Role | null>(null);      // null = not signed in
  const [checking, setChecking] = useState(getKey() !== null); // a stored key is being re-checked
  const [notice, setNotice] = useState<string | null>(null);  // shown on the sign-in page
  const [view, setView] = useState<View>("submit");
  const [workflowId, setWorkflowId] = useState<string | null>(null);
  const [reviewing, setReviewing] = useState<PendingApproval | null>(null);

  const isReviewer = role === "REVIEWER";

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

  // Any 401 from the API (the client has already removed the key) → back to sign-in
  useEffect(() => {
    setUnauthorizedHandler(() => {
      setRole(null);
      setNotice("Your API key is missing or no longer valid. Please sign in again.");
    });
  }, []);

  // A key from earlier in this tab (page refresh): ask the server who it belongs to.
  // A network or server error keeps the key — only a 401 removes it.
  useEffect(() => {
    if (getKey() === null) return;
    probeRole()
      .then(setRole)
      .catch((err) => setNotice(errorMessage(err)))
      .finally(() => setChecking(false));
  }, []);

  // Always start on Submit: the previous user may have been on a reviewer-only page,
  // which a requester cannot see (the page would be blank).
  function signedIn(newRole: Role) {
    setNotice(null);
    setView("submit");
    setRole(newRole);
  }

  function signOut() {
    clearKey();
    setRole(null);
    setNotice(null);
    setWorkflowId(null);
    setReviewing(null);
    setView("submit");
  }

  function open(id: string) {
    setWorkflowId(id);
    setView("detail");
  }

  function navButton(target: View, label: string) {
    return (
      <button onClick={() => setView(target)} className={view === target ? "active" : ""}>
        {label}
      </button>
    );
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
        {role && (
          <nav>
            {navButton("submit", "Submit Request")}
            {navButton("requests", isReviewer ? "All Requests" : "My Requests")}
            {isReviewer && navButton("inbox", "Approval Inbox")}
            {isReviewer && navButton("stats", "Statistics")}
            {navButton("policies", "Policies")}
            <button onClick={signOut}>Sign out ({isReviewer ? "reviewer" : "requester"})</button>
          </nav>
        )}
      </header>

      <main className="app-main">
        {checking && <p className="spinner">Checking your sign-in…</p>}
        {!checking && !role && <SignInPage notice={notice} onSignedIn={signedIn} />}

        {role && view === "submit" && <SubmitPage onSubmitted={open} />}
        {role && view === "requests" && <RequestsPage isReviewer={isReviewer} onOpen={open} />}
        {/* key: a different request gets a fresh page, never the previous one's packet or trace */}
        {role && view === "detail" && workflowId && (
          <StatusPage key={workflowId} workflowId={workflowId} isReviewer={isReviewer}
                      onOpenInbox={() => setView("inbox")} />
        )}
        {role && view === "policies" && <PoliciesPage />}

        {/* Reviewer-only pages: a requester can never reach these */}
        {isReviewer && view === "inbox" && (
          <InboxPage onReview={(item) => { setReviewing(item); setView("decision"); }} />
        )}
        {isReviewer && view === "decision" && reviewing && (
          <ApprovalPage item={reviewing} onDone={open} onBack={() => setView("inbox")} />
        )}
        {isReviewer && view === "stats" && <StatsPage />}
      </main>
    </div>
  );
}
