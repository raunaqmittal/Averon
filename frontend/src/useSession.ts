import { useEffect, useRef, useState } from "react";
import {
  ApiError, checkReady, clearKey, endDemo, errorMessage, getIdentity, getKey,
  setUnauthorizedHandler, startDemo, switchRole, type DemoRole, type Identity,
} from "./api/client";

let warming: Promise<boolean> | null = null;

// StrictMode, a restored login and an immediate click all share the same wake-up.
function warmUp() {
  if (!warming) {
    warming = (async () => {
      const until = Date.now() + 65000;
      do {
        if (await checkReady()) return true;
        await new Promise(resolve => setTimeout(resolve, 2500));
      } while (Date.now() < until);
      return false;
    })().finally(() => { warming = null; });
  }
  return warming;
}

export function useSession(onExit: () => void) {
  const [user, setUser] = useState<Identity | null>(null);
  const [restoring, setRestoring] = useState(!!getKey());
  const [ready, setReady] = useState<boolean | null>(null);
  const [slow, setSlow] = useState(false);
  const [busy, setBusy] = useState("");
  const [message, setMessage] = useState("");
  const [retryAt, setRetryAt] = useState(0);
  const [now, setNow] = useState(Date.now);
  const locked = useRef(false);
  const expiry = user?.expires_at ? Date.parse(user.expires_at) : 0;

  function reset(message: string) {
    clearKey();
    setUser(null);
    setRestoring(false);
    setMessage(message);
    setRetryAt(0);
    onExit();
  }

  useEffect(() => {
    setUnauthorizedHandler(() => reset("Your session ended. Sign in again or start a new demo."));
    return () => setUnauthorizedHandler(() => {});
  }, [onExit]);

  useEffect(() => {
    if (!expiry && retryAt <= Date.now()) return;
    const tick = () => {
      const time = Date.now();
      setNow(time);
      if (expiry && expiry <= time) reset("Your demo expired. Start a new session to continue with this draft.");
      if (retryAt && retryAt <= time) setRetryAt(0);
    };
    tick();
    const timer = setInterval(tick, retryAt ? 1000 : 10000);
    window.addEventListener("focus", tick);
    return () => {
      clearInterval(timer);
      window.removeEventListener("focus", tick);
    };
  }, [expiry, retryAt]);

  function report(err: unknown) {
    if (err instanceof ApiError) {
      if (err.status === 401) return;
      if (err.retryAfter) setRetryAt(Date.now() + err.retryAfter * 1000);
      if (err.status === 0 || err.status >= 500) setReady(false);
    }
    setMessage(errorMessage(err));
  }

  async function reconnect() {
    setMessage("");
    setReady(null);
    const ok = await warmUp();
    setReady(ok);
    if (!ok) return;
    if (getKey()) {
      try {
        setUser(await getIdentity());
        setRestoring(false);
      } catch (err) { report(err); }
    }
  }

  useEffect(() => {
    let stale = false;
    warmUp().then(async ok => {
      if (stale) return;
      setReady(ok);
      if (ok && restoring) {
        try {
          const me = await getIdentity();
          if (!stale) { setUser(me); setRestoring(false); }
        } catch (err) { if (!stale) report(err); }
      }
    });
    return () => { stale = true; };
  }, []);

  useEffect(() => {
    if (ready !== null) { setSlow(false); return; }
    const timer = setTimeout(() => setSlow(true), 1500);
    return () => clearTimeout(timer);
  }, [ready]);

  async function refresh() {
    if (!getKey()) return;
    try {
      setUser(await getIdentity());
    } catch (err) {
      if (getKey()) report(err);
    }
  }

  async function run(label: string, action: (actor: Identity) => Promise<void>, role?: DemoRole) {
    if (locked.current || restoring) return;
    locked.current = true;
    setBusy(label);
    setMessage("");
    try {
      if (!ready) {
        setReady(null);
        setBusy("Connecting…");
        const ok = await warmUp();
        setReady(ok);
        if (!ok) return;
      }
      let actor = user;
      if (!actor) {
        setBusy("Starting demo…");
        actor = await startDemo();
        setUser(actor);
      }
      if (role && actor.is_demo && actor.role !== role) {
        setBusy("Switching role…");
        actor = await switchRole(role);
        setUser(actor);
      }
      setBusy(label);
      await action(actor);
    } catch (err) {
      report(err);
      if (err instanceof ApiError && err.status === 429 && getKey()) await refresh();
    } finally {
      locked.current = false;
      setBusy("");
    }
  }

  async function signOut() {
    if (locked.current) return;
    setBusy("Signing out…");
    locked.current = true;
    try {
      if (user?.is_demo) await endDemo();
      reset("");
    } catch (err) {
      report(err);
      return false;
    } finally {
      locked.current = false;
      setBusy("");
    }
    return true;
  }

  return {
    user, setUser, restoring, busy, slow, ready, reconnect, refresh, run, signOut, reset,
    message, setMessage, minutes: Math.ceil((expiry - now) / 60000),
    retryIn: Math.max(0, Math.ceil((retryAt - now) / 1000)),
  };
}
