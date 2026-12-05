import { MODES } from "../theme.js";
import { SCREENS, TITLES, href } from "../router.js";

export default function Shell({ screen, overview, theme, children }) {
  const d = overview && overview.data;
  const n = overview ? overview.sources.length : 0;
  return (
    <>
      <header className="top">
        <div>
          <div className="brand">Personal analytics</div>
          <div className="sub">
            {d ? `${d.first} to ${d.last} · ${d.days} days · ${n} source${n === 1 ? "" : "s"}` : overview ? "no data yet" : ""}
          </div>
        </div>
        <nav aria-label="Screens">
          {SCREENS.map((s) => (
            <a key={s} href={href(s)} aria-current={s === screen ? "page" : undefined}>{TITLES[s]}</a>
          ))}
        </nav>
        <label className="theme">
          Colours{" "}
          <select value={theme.mode} onChange={(e) => theme.setMode(e.target.value)}>
            {MODES.map((m) => <option key={m} value={m}>{m === "auto" ? "as the system" : m}</option>)}
          </select>
        </label>
      </header>
      <main>{children}</main>
      <footer>
        Everything here is worked out on this computer from your own files. This page loads nothing from anywhere else, and
        the server answers only this computer.
      </footer>
    </>
  );
}
