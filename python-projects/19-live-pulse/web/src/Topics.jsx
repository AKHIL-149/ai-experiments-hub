import React, { useEffect, useState } from "react";
import Chart from "./Chart.jsx";
import { getJson } from "./api.js";
import { NAMES, ORDER, feeling, versusUsual } from "./format.js";

const MINUTES = 60;

function Trends({ trends, learning, choose }) {
  return (
    <section className="card" aria-label="Trending now">
      <h2>Trending in the last 10 minutes</h2>
      {learning.length > 0 && <p className="quiet">Still learning what is usual for {learning.join(", ")}: those are only the most mentioned.</p>}
      {!trends.length ? <p className="quiet">Nothing stands out.</p> : (
        <div className="scroll">
        <table>
          <thead><tr><th>Topic</th><th className="num">Mentions</th><th className="num">Vs usual</th><th>Mood</th><th>Seen on</th></tr></thead>
          <tbody>
            {trends.map((t) => (
              <tr key={t.term}>
                <td><button className="link" onClick={() => choose(t.term)}>{t.term}</button></td>
                <td className="num">{t.people}</td>
                <td className="num">{versusUsual(t)}</td>
                <td>{feeling(t.mood)}</td>
                <td>{t.sources.join(", ")}</td>
              </tr>
            ))}
          </tbody>
        </table>
        </div>
      )}
    </section>
  );
}

// The saved rows have only the minutes with mentions. Another minute counts as none only if it was heard; else it is a gap.
export function filled(series, source, at, heard) {
  const last = at - (at % 60);
  const by = new Map(series.filter((r) => r[1] === source).map((r) => [r[0], r[2]]));
  const listened = new Set(heard);
  return Array.from({ length: MINUTES }, (_, i) => {
    const t = last - (MINUTES - 1 - i) * 60;
    return [t, by.has(t) ? by.get(t) : listened.has(t) ? 0 : null];
  });
}

export default function Topics({ trends, learning, at }) {
  const [typed, setTyped] = useState("");
  const [term, setTerm] = useState("");
  const [found, setFound] = useState(null);
  const [problem, setProblem] = useState("");
  const minute = Math.floor(at / 60);

  useEffect(() => {
    if (!term) return undefined;
    let current = true;
    getJson(`/api/topic?term=${encodeURIComponent(term)}&at=${at}`)
      .then((reply) => current && (setFound(reply), setProblem("")))
      .catch((error) => current && setProblem(error.message));
    return () => { current = false; };
  }, [term, minute]);

  const search = (event) => {
    event.preventDefault();
    if (typed.trim().length >= 2) setTerm(typed.trim());
  };
  const present = found && found.term === term.toLowerCase() ? ORDER.filter((s) => found.series.some((r) => r[1] === s)) : [];

  return (
    <div className="two">
      <Trends trends={trends} learning={learning} choose={(t) => { setTyped(t); setTerm(t); }} />
      <section className="card" aria-label="Look up a topic">
        <h2>Look up any topic</h2>
        <form onSubmit={search}>
          <input aria-label="Topic" value={typed} onChange={(e) => setTyped(e.target.value)} placeholder="a word or a name" maxLength={100} />
          <button type="submit">Show</button>
        </form>
        {problem && <p className="state bad">{problem}</p>}
        {term && found && !present.length && !problem && <p className="quiet">No saved mentions of “{term}” in that hour. A word only one person used in a minute is not kept.</p>}
        {present.length > 0 && <p className="quiet">A minute in which only one person used a word counts as none. A break in the line is time that was not recorded.</p>}
        {present.map((source) => (
          <div key={source}>
            <h3>{NAMES[source]} mentioning “{found.term}”</h3>
            <Chart points={filled(found.series, source, found.at, found.heard[source])} unit="mentions" label={`${found.term} on ${source}, last hour`} />
          </div>
        ))}
      </section>
    </div>
  );
}
