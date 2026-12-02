import { useEffect, useState } from "react";
import { AudioLines, LockKeyhole } from "lucide-react";
import App from "./App";

export function AccessGate() {
  const [ready, setReady] = useState<boolean | null>(null),
    [key, setKey] = useState(""),
    [error, setError] = useState(""),
    [busy, setBusy] = useState(false);
  useEffect(() => {
    void fetch("/api/auth/status")
      .then((r) => r.json())
      .then((r: { authenticated: boolean }) => setReady(r.authenticated))
      .catch(() => setError("Cannot reach the warehouse backend."));
  }, []);
  if (ready) return <App />;
  return (
    <div className="access-screen">
      <section className="card access-card">
        <div className="brand">
          <span className="brand-icon">
            <AudioLines />
          </span>
          <span>
            Vaani<span className="green">Setu</span>
            <small>OPERATIONS ACCESS</small>
          </span>
        </div>
        <h2>
          {ready === null
            ? "Connecting to operations…"
            : "Sign in to operations"}
        </h2>
        <p className="muted">
          Enter your operations access key to open the receiving workspace.
        </p>
        {error && (
          <p className="red" role="alert">
            {error}
          </p>
        )}
        {ready === false && (
          <form
            onSubmit={async (e) => {
              e.preventDefault();
              setBusy(true);
              setError("");
              try {
                const r = await fetch("/api/auth/login", {
                  method: "POST",
                  headers: { "Content-Type": "application/json" },
                  body: JSON.stringify({ access_key: key }),
                });
                if (!r.ok)
                  throw new Error(
                    "Sign-in failed. Check the key or retry later.",
                  );
                setKey("");
                setReady(true);
              } catch (err) {
                setError(err instanceof Error ? err.message : "Sign-in failed");
              } finally {
                setBusy(false);
              }
            }}
          >
            <label>
              Operations access key
              <input
                type="password"
                autoComplete="current-password"
                aria-label="Operations access key"
                value={key}
                onChange={(e) => setKey(e.target.value)}
              />
            </label>
            <button className="button primary full" disabled={busy || !key}>
              <LockKeyhole size={16} />
              Open operations workspace
            </button>
          </form>
        )}
      </section>
    </div>
  );
}
