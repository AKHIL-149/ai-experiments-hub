import { useState } from "react";
import { get } from "../api.js";
import Table from "./Table.jsx";
import { ErrorNote, Loading } from "./Status.jsx";

export const EXAMPLES = [
  "How many commits did I make last week?",
  "Which weekday do I have the most meetings?",
  "How much time did I spend on leisure sites in March?",
  "When do I usually start on weekdays?",
  "Which sites took the most time last month?",
];

export default function Ask() {
  const [question, setQuestion] = useState("");
  const [parser, setParser] = useState("rules");
  const [state, setState] = useState({ result: null, error: null, loading: false });

  async function ask(q) {
    const text = (q ?? question).trim();
    if (!text) return;
    setQuestion(text);
    setState({ result: null, error: null, loading: true });
    try {
      const result = await get("/api/ask", { q: text, parser });
      setState({ result, error: null, loading: false });
    } catch (error) {
      setState({ result: null, error, loading: false });
    }
  }

  const r = state.result;
  return (
    <section>
      <h1>Ask</h1>
      <p className="sub">
        A question in plain words is turned into a small query plan; code checks the plan and computes the answer from your
        data. The parser never sees the data and never writes a number.
      </p>
      <form className="ask" onSubmit={(e) => { e.preventDefault(); ask(); }}>
        <input type="text" aria-label="Question" value={question} maxLength={300} placeholder="Which weekday do I have the most meetings?"
          onChange={(e) => setQuestion(e.target.value)} />
        <select aria-label="Who reads the question" value={parser} onChange={(e) => setParser(e.target.value)}>
          <option value="rules">keyword rules</option>
          <option value="model">local model (Ollama)</option>
        </select>
        <button type="submit" disabled={!question.trim() || state.loading}>Ask</button>
      </form>
      <p className="examples">
        Try:{" "}
        {EXAMPLES.map((e) => (
          <button key={e} type="button" className="chip" onClick={() => ask(e)}>{e}</button>
        ))}
      </p>
      {parser === "model" && (
        <p className="note">
          The keyword rules scored as well as the best local model on held-out questions (35 of 40 each), so they are the default.
          The model runs on this computer through Ollama; if it is not running, the rules read the question and the answer says so.
        </p>
      )}
      {state.loading && <Loading what="the answer" />}
      {state.error && <ErrorNote error={state.error} />}
      {r && (
        <div className="answer card">
          <p className="understood">Understood as: {r.understood}</p>
          <p className="big">{r.answer}</p>
          {r.notes.map((n) => <p key={n} className="note">Note: {n}</p>)}
          {r.table.length > 1 && <Table rows={r.table} />}
          <details>
            <summary>The plan ({r.source}) and the rows behind the answer ({r.evidence.length})</summary>
            <pre>{JSON.stringify(r.plan, null, 1)}</pre>
            <Table rows={r.evidence} limit={20} />
          </details>
        </div>
      )}
    </section>
  );
}
