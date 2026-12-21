import { useCallback, useEffect, useRef, useState } from "react";
import * as api from "./api.js";
import Chat from "./Chat.jsx";
import Dials from "./Dials.jsx";
import Timeline from "./Timeline.jsx";
import { applyEvent, emptyRun } from "./timeline.js";

function useNow(active, startRef) {
  const [now, setNow] = useState(0);
  useEffect(() => {
    if (!active) return undefined;
    let raf;
    const tick = () => {
      setNow((performance.now() - startRef.current) / 1000);
      raf = requestAnimationFrame(tick);
    };
    raf = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(raf);
  }, [active, startRef]);
  return now;
}

export default function App() {
  const [state, setState] = useState(null);
  const [history, setHistory] = useState([]);       // each: {question, fresh, run}
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const startRef = useRef(0);
  const abortRef = useRef(null);
  const now = useNow(busy, startRef);

  const refresh = useCallback(async () => {
    try {
      setState(await api.getState());
    } catch (e) {
      setError(e.message);
    }
  }, []);
  useEffect(() => { refresh(); }, [refresh]);
  useEffect(() => () => abortRef.current?.abort(), []);

  const guard = async (fn) => {
    setError("");
    try {
      await fn();
    } catch (e) {
      setError(e.message || "Something went wrong.");
    }
    await refresh();
  };

  const ask = async (question, fresh = false) => {
    setBusy(true);
    setError("");
    const controller = new AbortController();
    abortRef.current = controller;
    const index = history.length;
    setHistory((h) => [...h, { question, fresh, run: emptyRun() }]);
    startRef.current = performance.now();
    try {
      await api.ask(question, fresh, (ev) => {
        if (ev.type === "error") { setError(ev.message || "Something went wrong."); return; }
        if (ev.type === "plan") startRef.current = performance.now();
        setHistory((h) => h.map((t, i) => (i === index ? { ...t, run: applyEvent(t.run, ev) } : t)));
      }, controller.signal);
    } catch (e) {
      setError(e.message || "Something went wrong.");
    } finally {
      setBusy(false);
      await refresh();
    }
  };

  if (!state) {
    return <main><p className={error ? "error" : "note"} role={error ? "alert" : "status"}>{error || "Loading…"}</p></main>;
  }
  const services = Object.fromEntries(state.services.map((s) => [s.name, s]));
  const last = history[history.length - 1];
  const current = last ? last.run : emptyRun();
  return (
    <>
      <header className="top">
        <span className="brand">Trip concierge</span>
        <span className="sub">One question, six services, and you can see (and break) every step.</span>
      </header>
      <main className="layout">
        <section aria-labelledby="h-chat">
          <h2 id="h-chat">1 · Ask</h2>
          <Chat examples={state.examples} history={history} busy={busy} error={error}
            onAsk={(q) => ask(q, false)} onAgain={() => last && ask(last.question, true)} canAgain={!!last} />
        </section>
        <section aria-labelledby="h-did">
          <h2 id="h-did">2 · What it did</h2>
          <Timeline run={current} now={now} services={services} running={busy} />
        </section>
        <section aria-labelledby="h-dials">
          <h2 id="h-dials">3 · Dials</h2>
          <Dials state={state} busy={false}
            onService={(name, body) => guard(() => api.setService(name, body.mode, Object.fromEntries(Object.entries(body).filter(([k]) => k !== "mode"))))}
            onSource={(name, source) => guard(() => api.setSource(name, source))}
            onDials={(d) => guard(() => api.setDials(d))}
            onClearCache={() => guard(api.clearCache)}
            onReset={() => guard(api.resetAll)} />
        </section>
      </main>
      <footer>Everything runs on this computer. The six services are invented; nothing here is a real booking or price.</footer>
    </>
  );
}
