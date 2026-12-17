import { useCallback, useEffect, useState } from "react";
import { endDemo, getDirectory, startDemo, submitWorkflow, type DemoRole, type Directory } from "./api/client";
import { Icon, Mark } from "./components/Icon";
import { Banner, Choice, Detail, Dialog, Empty, PageHead, Progress, Shell } from "./components/Workspace";
import AboutPage from "./pages/AboutPage";
import InboxPage from "./pages/InboxPage";
import PoliciesPage from "./pages/PoliciesPage";
import RequestsPage from "./pages/RequestsPage";
import SignInPage from "./pages/SignInPage";
import StatsPage from "./pages/StatsPage";
import StatusPage from "./pages/StatusPage";
import SubmitPage, { draftKey } from "./pages/SubmitPage";
import WelcomePage from "./pages/WelcomePage";
import { useSession } from "./useSession";
import "./App.css";

const destinations = {
  new: "New request", requests: "My requests", inbox: "Inbox",
  policies: "Policies", stats: "Statistics", about: "About",
};
type Page = keyof typeof destinations;
type Panel = "menu" | "account" | "roles" | "session" | "login" | "exit" | "restart";
const roleNames = { REQUESTER: "Requester", MANAGER: "Manager", FINANCE: "Finance" };

function route() {
  const [, name, id] = location.hash.split("/");
  const page: Page = Object.prototype.hasOwnProperty.call(destinations, name) ? name as Page : "new";
  return { page, id: /^[\da-f-]{36}$/i.test(id) ? id : "" };
}

function go(page: Page, id = "") {
  location.hash = "/" + page + (id ? "/" + id : "");
}

export default function App() {
  const [{ page, id }, setRoute] = useState(route);
  const [welcome, setWelcome] = useState(() => !sessionStorage.getItem("averon_welcomed"));
  const [panel, setPanel] = useState<Panel | null>(null);
  const [guide, setGuide] = useState(() => sessionStorage.getItem("averon_guide") !== "off");
  const [cleared, setCleared] = useState(0); // remounts the editor when its draft is removed
  const [reuse, setReuse] = useState(""); // text of a request being corrected
  const [directory, setDirectory] = useState<Directory | null>(null);
  const home = useCallback(() => {
    setPanel(null);
    go("new");
  }, []);
  const session = useSession(home);
  const { user, busy, restoring, message, minutes, ready, slow, retryIn } = session;
  const demo = !user || user.is_demo;
  const reviewer = !!user?.can_review;
  const restricted = page === "inbox" || page === "stats";
  const pages = (Object.keys(destinations) as Page[]).filter(key =>
    demo || reviewer || (key !== "inbox" && key !== "stats"));
  const free = page === "new" || page === "about"; // these need no session
  const locked = !user && !restoring && !free; // a link to an inner page, with no session yet
  const active = user || locked || free ? page : "new";
  const staffId = !demo ? user.user_id : undefined;
  const runs = user?.runs_remaining;

  useEffect(() => {
    const navigate = () => {
      setRoute(route());
      setPanel(null);
      window.scrollTo(0, 0);
      document.querySelector("main")?.focus({ preventScroll: true });
    };
    window.addEventListener("hashchange", navigate);
    return () => window.removeEventListener("hashchange", navigate);
  }, []);

  useEffect(() => {
    document.title = (welcome ? "Welcome" : id ? "Purchase request" : destinations[active]) + " · Averon";
  }, [welcome, active, id]);

  // Remembered for this tab from the start, so a refresh never shows the welcome again.
  useEffect(() => sessionStorage.setItem("averon_welcomed", "1"), []);

  function toggleGuide() {
    sessionStorage.setItem("averon_guide", guide ? "off" : "on");
    setGuide(!guide);
  }

  const close = () => setPanel(null);
  const toAccount = () => setPanel("account");

  function navigate(next: Page) {
    close();
    session.setMessage("");
    if (next === "new" && user?.is_demo && !user.can_submit) select("REQUESTER", "new");
    else if (user || next === "new" || next === "about") go(next);
    else session.run("Opening…", async () => go(next)); // the first visit starts a private demo
  }

  function select(role: DemoRole, next?: Page) {
    close();
    session.run("Switching role…", async actor => {
      if (next) go(next);
      else if (!actor.can_review && restricted) go(id ? "requests" : "new", id);
      else if (actor.can_review && active === "new") go("inbox");
    }, role);
  }

  function clearDraft() {
    sessionStorage.removeItem(draftKey(staffId));
    setCleared(cleared + 1);
  }

  /** A fresh demo, opened at the editor. An existing one is ended first. */
  function startNew() {
    close();
    session.run("Starting demo…", async () => {
      if (user) {
        await endDemo();
        session.setUser(null);
        clearDraft();
        session.setUser(await startDemo());
      }
      go("new");
    });
  }

  function submit(text: string, department: string) {
    session.run("Submitting…", async () => {
      const workflow = await submitWorkflow(text, department);
      go("requests", workflow);
      await session.refresh();
    });
  }

  function navButton(next: Page, mobile: boolean) {
    const label = !demo && reviewer && next === "requests" ? "All requests" : destinations[next];
    if (mobile) return <Choice key={next} onClick={() => navigate(next)}>{label}</Choice>;
    return <button key={next} disabled={!!busy || restoring} onClick={() => navigate(next)}
      aria-current={active === next ? "page" : undefined}
      className={active === next ? "selected" : ""}>{label}</button>;
  }

  const notice = message || ready === false ? (
    <Banner title={retryIn ? "Please wait" : ready === false ? "Connection unavailable" : "Please note"}
      action={ready === false || restoring
        ? <button className="quiet" disabled={!!busy} onClick={session.reconnect}>Reconnect</button>
        : <button className="quiet" onClick={() => session.setMessage("")}>Dismiss</button>}>
      {message || "The service hasn’t responded. Your draft is still here."}
      {retryIn > 0 && ` Try again in ${retryIn > 90 ? `about ${Math.ceil(retryIn / 60)} minutes` : `${retryIn} seconds`}.`}
    </Banner>
  ) : slow ? (
    <Banner title="Connecting to Averon">The service can take about a minute to wake up. {busy ? "Keep this tab open." : "You can keep editing."}</Banner>
  ) : null;

  // Demo only: reviewer buttons for the inbox and for pages a requester cannot open.
  const reviewers = demo && <div className="rolebuttons">
    {(["MANAGER", "FINANCE"] as const).map(role => (
      <button key={role} className="quiet" disabled={role === user?.role || !!busy}
              onClick={() => select(role)}>
        <Icon name="user" size={16} />{roleNames[role]}{role === user?.role && " · Current"}
      </button>
    ))}
  </div>;

  const usage = <button className="usage" onClick={() => setPanel("session")} disabled={!!busy || restoring}>
    <Icon name="guide" size={15} />
    {user ? demo ? "Demo" : "Staff" : "Private demo"}
    <b>·</b>
    {user ? demo ? `${runs} ${runs === 1 ? "run" : "runs"} left` : user.label : "No key needed"}
    <Icon name="down" size={14} />
  </button>;

  // useSession is already waking the server up while the visitor reads this.
  if (welcome) return <WelcomePage onDone={() => setWelcome(false)} />;

  return (
    <div className={`app${guide ? "" : " nohelp"}`}>
      <div className="body">
        <header>
          <div className="headin">
            <button className="menu" aria-label="Open navigation" disabled={!!busy || restoring}
                    onClick={() => setPanel("menu")}><Icon name="menu" size={21} /></button>
            <button className="brand" aria-label="About Averon" disabled={!!busy || restoring}
                    onClick={() => navigate("about")}><Mark />Averon</button>
            <nav aria-label="Workspace">{pages.map(next => navButton(next, false))}</nav>
            <div className="right">
              <button className="guide" aria-pressed={guide} aria-label="Guide me" onClick={toggleGuide}>
                <Icon name="guide" size={17} /><span>Guide me</span><i />
              </button>
              <button className="role" onClick={() => setPanel(demo ? "account" : "session")}
                      disabled={restoring || !!busy} aria-haspopup="dialog">
                <span className="avatar"><Icon name="user" size={15} /></span>
                {user?.label ?? (restoring ? "Connecting" : "Requester")}<Icon name="down" size={14} />
              </button>
            </div>
          </div>
        </header>
        <main tabIndex={-1}>
          {user?.is_demo && minutes <= 5 && <Banner title="Session ending soon">
            {minutes > 0 ? `About ${minutes} min remaining.` : "Your session is ending."} Your draft stays in this tab. History is private to this session.
          </Banner>}
          {active !== "new" && notice}
          {active !== "new" && busy && <p role="status" className="busy">{busy}</p>}
          {active === "about" ? <AboutPage /> : restoring ? <>
            {notice}
            {ready !== false && !message && <p role="status" className="spinner">Restoring your workspace…</p>}
            {(ready === false || message) && <button className="quiet" onClick={() => session.reset("")}>Forget this login</button>}
          </> : active === "new" ? <>
            <Progress step={0}>{usage}</Progress>
            <SubmitPage key={`${staffId ?? "demo"}${cleared}`} staffId={staffId} guide={guide} hideGuide={toggleGuide}
              busy={busy} onSubmit={submit} exhausted={runs === 0} canSubmit={user?.can_submit ?? true}
              onRequester={() => select("REQUESTER", "new")} onHistory={() => navigate("requests")}
              notice={notice} reuse={reuse} onReused={() => setReuse("")}
              directory={directory} closeDirectory={() => setDirectory(null)}
              openDirectory={() => session.run("Opening…", async () => setDirectory(await getDirectory()))} />
          </> : locked ? (
            <Empty title={id ? "This request is private" : "Start a session to open this page"} action={
              <div className="rolebuttons">
                <button className="quiet" disabled={!!busy} onClick={() => session.run("Starting demo…", async () => { if (id) go("requests"); })}>Start private demo</button>
                <button className="quiet" disabled={!!busy} onClick={() => setPanel("login")}>Staff sign in</button>
              </div>}>
              {id ? "Only the session or staff account that created it can open it." : "No key is needed for the private demo."}
            </Empty>
          ) : (
            <Shell.Provider key={user?.user_id} value={{ guide, hideGuide: toggleGuide, usage }}>
              {restricted && !reviewer ? <>
                <PageHead head={active === "inbox" ? "Approval inbox" : "Statistics"}>
                  {demo ? "Your requester role cannot decide purchases. Choose a demo reviewer to continue."
                        : "Only a reviewer can open this page."}
                </PageHead>
                <Empty title={demo ? "Choose a reviewer" : "Reviewer access"} action={reviewers}>
                  {demo ? "Manager handles standard reviews. Finance can also review escalated purchases."
                        : "Your account can submit and track requests."}
                </Empty>
              </> : <>
                {id && (active === "requests" || active === "inbox") ?
                  <StatusPage key={id} workflowId={id} demo={demo} isReviewer={reviewer} usage={usage}
                    editsLeft={user!.edits_remaining} run={session.run} onDecided={session.refresh}
                    onRole={role => select(role)} onNew={() => navigate("new")} onList={() => navigate("requests")}
                    onReuse={text => { setReuse(text); navigate("new"); }} />
                : active === "requests" ?
                  <RequestsPage isReviewer={reviewer && !demo} onOpen={wf => go("requests", wf)}
                    onNew={() => navigate("new")} />
                : active === "inbox" ?
                  <InboxPage role={user!.label} roles={reviewers}
                    onReview={item => go("inbox", item.workflow_id)} /> : null}
                {active === "policies" && <PoliciesPage />}
                {active === "stats" && <StatsPage />}
              </>}
            </Shell.Provider>
          )}
        </main>
        <footer>
          <span><Mark size={16} />Synthetic data only · AI processing · No real orders</span>
          <div>
            {!user && !restoring && <button className="link" onClick={() => setPanel("login")} disabled={!!busy}>Staff sign in</button>}
            <button className="link" onClick={() => setPanel("session")} disabled={!!busy || restoring}>
              {demo ? "Demo mode controls" : "Staff account"}<Icon name="next" size={14} />
            </button>
          </div>
        </footer>
      </div>

      {panel === "menu" && <Dialog title="Averon" close={close}>
        {pages.map(next => navButton(next, true))}
        <Choice onClick={() => setPanel("session")}>{demo ? "Demo mode controls" : "Staff account"}</Choice>
      </Dialog>}
      {panel === "account" && <Dialog title="Your demo" close={close}>
        <Choice onClick={() => setPanel("roles")}>Switch role</Choice>
        <Choice onClick={() => setPanel("session")}>Demo mode controls</Choice>
        {!user && <Choice onClick={() => setPanel("login")}>Staff sign in</Choice>}
      </Dialog>}
      {panel === "roles" && <Dialog title="Switch role" close={close} back={toAccount}>
        <p>Each role has its own permissions in this private demo. Switching roles never decides a request.</p>
        {(user?.roles ?? Object.keys(roleNames) as DemoRole[]).map(role => <Choice key={role} disabled={role === (user?.role ?? "REQUESTER")} onClick={() => select(role)}>
            {roleNames[role]}{role === (user?.role ?? "REQUESTER") ? " · Current" : ""}
          </Choice>)}
      </Dialog>}
      {panel === "session" && <Dialog title={demo ? "Demo mode controls" : "Staff account"} close={close} back={demo ? toAccount : undefined}>
        <p>{demo ? "Use synthetic data only. AI providers process submitted requests. Ending access leaves recorded activity on the server." : "Your API key is held in this tab."}</p>
        {user && <Detail label="Current role">{user.label}</Detail>}
        {user?.is_demo && <>
          <Detail label="New runs remaining">{runs}</Detail>
          <Detail label="Edit rechecks remaining">{user.edits_remaining}</Detail>
          <Detail label="Session expires">{new Date(user.expires_at!).toLocaleTimeString()}</Detail>
          <p>Shared AI limits can also affect availability.</p>
        </>}
        {demo && <Choice onClick={() => user ? setPanel("restart") : startNew()}>Start new demo</Choice>}
        {user && <Choice onClick={() => setPanel("exit")}>{demo ? "End demo" : "Sign out"}</Choice>}
      </Dialog>}
      {(panel === "exit" || panel === "restart") && <Dialog close={close} back={() => setPanel("session")}
          title={panel === "restart" ? "Start a new demo?" : demo ? "End this demo?" : "Sign out?"}>
        <p>This clears your draft and access in this tab. {demo && "You won’t be able to reopen this session."}</p>
        <div className="actions">
          <button className="quiet" onClick={close}>Cancel</button>
          {panel === "restart" ? <button className="primary" onClick={startNew}>Start new demo</button>
            : <button className="primary" onClick={async () => {
                close();
                if (await session.signOut()) {
                  clearDraft();
                  if (demo) setWelcome(true); // the next visitor starts from the beginning
                }
              }}>{demo ? "End demo" : "Sign out"}</button>}
        </div>
      </Dialog>}
      {panel === "login" && <Dialog title="Staff sign in" close={close} back={toAccount}>
        <SignInPage onSignedIn={actor => {
          session.setUser(actor);
          session.setMessage("");
          close();
          if (page === "new") go("new");
        }} />
      </Dialog>}
    </div>
  );
}
