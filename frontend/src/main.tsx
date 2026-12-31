import { StrictMode, useEffect, useState } from "react";
import { createRoot } from "react-dom/client";

type State = "checking" | "ok" | "degraded" | "unavailable";

// Phase 1 foundation only: shows that the frontend reaches the API and database.
function useHealth(path: string): State {
  const [state, setState] = useState<State>("checking");
  useEffect(() => {
    const ctl = new AbortController();
    fetch(path, { signal: ctl.signal })
      .then(async (r) => setState(r.ok ? (await r.json()).status : "unavailable"))
      .catch(() => ctl.signal.aborted || setState("unavailable"));
    return () => ctl.abort();
  }, [path]);
  return state;
}

function App() {
  const api = useHealth("/api/health");
  const db = useHealth("/api/health/db");
  return (
    <main style={{ fontFamily: "system-ui", maxWidth: 560, margin: "4rem auto", padding: "0 1rem" }}>
      <h1>VIBRO AI</h1>
      <p>Phase 1: field registry and ground truth</p>
      <dl>
        <dt>API</dt><dd data-testid="api">{api}</dd>
        <dt>Database</dt><dd data-testid="db">{db}</dd>
      </dl>
    </main>
  );
}

createRoot(document.getElementById("root")!).render(<StrictMode><App /></StrictMode>);
