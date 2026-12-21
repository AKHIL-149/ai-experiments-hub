import { useState } from "react";

function Answer({ answer }) {
  if (!answer) return null;
  return (
    <div className="answer">
      <p className="headline">{answer.headline}</p>
      {answer.lines.length > 0 && <ul>{answer.lines.map((l) => <li key={l}>{l}</li>)}</ul>}
      {answer.problems.length > 0 && (
        <ul className="problems">{answer.problems.map((p) => <li key={p}><strong>Could not find:</strong> {p}</li>)}</ul>
      )}
      {answer.checks.map((c) => <p key={c.name} className={`check ${c.ok === true ? "good" : c.ok === false ? "bad" : ""}`}>{c.ok === true ? "✓ " : c.ok === false ? "✕ " : ""}{c.message}</p>)}
      {answer.cost && <p className="note">{answer.cost}</p>}
    </div>
  );
}

export default function Chat({ examples, history, busy, error, onAsk, onAgain, canAgain }) {
  const [text, setText] = useState("");
  const submit = (e) => {
    e.preventDefault();
    const q = text.trim();
    if (!q || busy) return;
    onAsk(q);
    setText("");
  };
  return (
    <div className="chat">
      <form className="ask" onSubmit={submit}>
        <input value={text} onChange={(e) => setText(e.target.value)} placeholder="Ask a trip question…" aria-label="Your question" maxLength={500} />
        <button type="submit" className="primary" disabled={busy || !text.trim()}>Ask</button>
      </form>
      <div className="chips" aria-label="Example questions">
        {examples.map((q) => <button key={q} type="button" className="chip" disabled={busy} onClick={() => onAsk(q)}>{q}</button>)}
      </div>
      {error && <p className="error" role="alert">{error}</p>}
      <div className="turns" aria-live="polite">
        {history.map((t, i) => (
          <div key={i} className="turn">
            <p className="you">{t.question}{t.fresh ? <span className="badge"> asked fresh</span> : null}</p>
            {t.run.answer ? <Answer answer={t.run.answer} /> : <p className="note">Working on it…</p>}
          </div>
        ))}
      </div>
      {canAgain && (
        <button type="button" disabled={busy} onClick={onAgain}>Ask again, fresh (skip remembered answers)</button>
      )}
    </div>
  );
}
