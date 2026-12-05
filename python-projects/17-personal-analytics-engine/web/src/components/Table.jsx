import { useState } from "react";

// A plain table. columns: [{ key, label, format }]; without them, every key of the first row. Long tables show `limit`
// rows and a button for the rest. Every cell is rendered as text, so nothing in the data can become markup.
export default function Table({ rows, columns, limit = 50, caption }) {
  const [all, setAll] = useState(false);
  if (!rows || rows.length === 0) return <p className="note">No rows.</p>;
  const cols = columns || Object.keys(rows[0]).map((key) => ({ key, label: key }));
  const shown = all ? rows : rows.slice(0, limit);
  const cell = (c, row) => {
    const v = row[c.key];
    if (c.format) return c.format(v, row);
    if (v === null || v === undefined) return "–";
    if (typeof v === "number") return Number.isInteger(v) ? v.toLocaleString("en-US") : v.toFixed(2);
    if (typeof v === "object") return JSON.stringify(v);
    return String(v);
  };
  return (
    <div className="scroll">
      <table>
        {caption && <caption>{caption}</caption>}
        <thead>
          <tr>{cols.map((c) => <th key={c.key} scope="col">{c.label}</th>)}</tr>
        </thead>
        <tbody>
          {shown.map((row, i) => (
            <tr key={i}>{cols.map((c) => <td key={c.key}>{cell(c, row)}</td>)}</tr>
          ))}
        </tbody>
      </table>
      {rows.length > limit && (
        <button type="button" className="link" onClick={() => setAll(!all)}>
          {all ? `Show the first ${limit}` : `Show all ${rows.length} rows`}
        </button>
      )}
    </div>
  );
}
