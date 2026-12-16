import { useState } from "react";
import { errorMessage, signIn, type Identity } from "../api/client";

export default function SignInPage({ onSignedIn }: { onSignedIn: (user: Identity) => void }) {
  const [key, setKey] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    if (!key.trim() || loading) return;
    setLoading(true);
    setError("");
    try {
      onSignedIn(await signIn(key));
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setLoading(false);
    }
  }

  return (
    <form onSubmit={handleSubmit}>
      <p>Use your staff key to open the staff workspace. Your key stays in this browser tab.</p>
      <label htmlFor="api-key">API key</label>
      <input id="api-key" type="password" autoComplete="off" required value={key}
             onChange={e => setKey(e.target.value)} aria-invalid={!!error}
             aria-describedby={error ? "key-error" : undefined} />
      {error && <p id="key-error" role="alert" className="error-msg">{error}</p>}
      <button className="primary" type="submit" disabled={loading || !key.trim()}>
        {loading ? "Checking…" : "Sign in"}
      </button>
    </form>
  );
}
