import { useState } from "react";
import { errorMessage, signIn, type Role } from "../api/client";

interface Props {
  notice: string | null; // why the user was sent here (for example an expired key)
  onSignedIn: (role: Role) => void;
}

export default function SignInPage({ notice, onSignedIn }: Props) {
  const [key, setKey] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    setLoading(true);
    setError(null);
    try {
      onSignedIn(await signIn(key));
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setLoading(false);
    }
  }

  return (
    <div className="card">
      <h2>Sign in</h2>
      <p className="hint">
        Enter the API key you were given. It is kept only for this browser tab and is
        removed when you sign out or close the tab.
      </p>
      {notice && !error && <p className="error-msg" style={{ marginBottom: 12 }}>{notice}</p>}

      <form onSubmit={handleSubmit}>
        <label htmlFor="api-key">API key</label>
        <input
          id="api-key"
          type="password"
          autoComplete="off"
          value={key}
          onChange={(e) => setKey(e.target.value)}
          placeholder="Paste your API key"
        />
        {error && <p className="error-msg" style={{ marginBottom: 12 }}>{error}</p>}
        <button className="btn btn-primary" type="submit" disabled={loading || !key.trim()}>
          {loading ? "Checking…" : "Sign in"}
        </button>
      </form>
    </div>
  );
}
