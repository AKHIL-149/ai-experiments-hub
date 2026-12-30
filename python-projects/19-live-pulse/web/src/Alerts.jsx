import React from "react";
import { when } from "./format.js";

export default function Alerts({ title, rows, empty }) {
  return (
    <section className="card" aria-label={title}>
      <h2>{title}</h2>
      {!rows.length && <p className="quiet">{empty}</p>}
      <ul className="alerts">
        {rows.map((a, i) => (
          <li key={`${a.opened}-${i}`}>
            <p>
              <span className={a.open ? "tag open" : "tag"}>{a.open ? "● open" : "ended"}</span> {a.text}
            </p>
            {a.headlines.map((h) => <p className="headline" key={h}>Headline: {h}</p>)}
            {a.same?.length > 0 && (
              <details>
                <summary>{a.same.length} more {a.same.length === 1 ? "alert" : "alerts"} about the same thing</summary>
                <ul>{a.same.map((text) => <li key={text}>{text}</li>)}</ul>
              </details>
            )}
            {a.note && <p className="note">Local model’s guess: {a.note}</p>}
            <p className="quiet">first seen {when(a.opened)}</p>
          </li>
        ))}
      </ul>
    </section>
  );
}
