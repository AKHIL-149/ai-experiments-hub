export const FILES = [
  ["events.csv", "every event as stored, with times in the local time they happened in"],
  ["sources.csv", "what was imported and when (file paths are never stored)"],
  ["days.csv", "one row per day: minutes by kind of activity, focus, and the counts"],
  ["insights.json", "the findings that passed their tests, with the rows each rests on"],
  ["report.json", "the numbers of a report over all the data"],
  ["forecast.json", "the next 7 days and how every method did on held-out weeks"],
  ["suggest.json", "the comparisons written in advance and what each showed"],
];

export default function Export() {
  return (
    <section>
      <h1>Export</h1>
      <p className="sub">Everything this tool knows about you, as one zip of plain CSV and JSON files, for a spreadsheet or another program.</p>
      <p>
        <a className="button" href="/api/export" download>Download everything (.zip)</a>
      </p>
      <div className="scroll">
        <table>
          <thead><tr><th scope="col">file</th><th scope="col">what is in it</th></tr></thead>
          <tbody>{FILES.map(([f, what]) => <tr key={f}><td><code>{f}</code></td><td className="wrap">{what}</td></tr>)}</tbody>
        </table>
      </div>
      <p className="note">
        The zip is made on this computer and goes straight to your downloads; it never passes anywhere else. Text that a
        spreadsheet would run as a formula (starting with = + - @) gets a &apos; in front. The same zip from the command line:{" "}
        <code>python -m src.cli export</code>, written readable by you only.
      </p>
    </section>
  );
}
