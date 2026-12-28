import React, { useEffect, useState } from "react";
import Alerts from "./Alerts.jsx";
import Replay from "./Replay.jsx";
import Sources from "./Sources.jsx";
import Topics from "./Topics.jsx";
import { follow, getJson } from "./api.js";
import { when } from "./format.js";

export default function App() {
  const [live, setLive] = useState(null);
  const [connected, setConnected] = useState(true);
  const [at, setAt] = useState(null);          // null: live
  const [past, setPast] = useState(null);
  const [playing, setPlaying] = useState(false);
  const [problem, setProblem] = useState("");

  useEffect(() => follow((message) => {
    if (message.problem) setProblem(message.problem);
    else { setLive(message); setProblem(""); }
  }, setConnected), []);

  useEffect(() => {
    if (at === null) return undefined;
    let current = true;
    getJson(`/api/snapshot?at=${at}`)
      .then((reply) => current && setPast(reply))
      .catch((error) => current && setProblem(error.message));
    return () => { current = false; };
  }, [at]);

  const backToLive = () => { setAt(null); setPast(null); setPlaying(false); };
  const picture = at === null ? live : past;
  const silent = picture && picture.live && !Object.values(picture.sources).some((s) => s.delivering);

  return (
    <main>
      <header>
        <h1>Live Pulse</h1>
        <p className="quiet">What Wikipedia, Bluesky and the news are doing, from real public feeds.</p>
        <p className={at === null ? "badge" : "badge past"}>
          {at !== null ? `Replay of what was recorded, as at ${when(at)}` : connected && picture ? `Live, updated ${when(picture.at)}` : "Connecting…"}
        </p>
      </header>
      {!connected && <p className="banner">▲ The dashboard server is not answering. What you see may be old. Trying again…</p>}
      {problem && <p className="banner">▲ {problem}</p>}
      {silent && <p className="banner">▲ Nothing is being received. Start the recorder in a terminal: python3 -m src</p>}
      {!picture ? <p>Loading…</p> : (
        <>
          <Replay stretches={(live || picture).stretches} at={at} playing={playing} choose={setAt} play={setPlaying} live={backToLive} />
          <Sources series={picture.series} sources={picture.sources} past={!picture.live} />
          <div className="two">
            <Alerts title="Stories in more than one source" rows={picture.alerts.filter((a) => a.kind === "story")}
              empty="No subject has turned up in two sources in the 24 hours before this moment." />
            <Alerts title="Alerts" rows={picture.alerts.filter((a) => a.kind !== "story")}
              empty="No alerts. They need 30 minutes of history first." />
          </div>
          <Topics trends={picture.trends} learning={picture.learning} at={picture.at} />
          {picture.live && (
            <section className="card" aria-label="Forecast">
              <h2>Next 15 minutes</h2>
              {picture.forecasts.map((line) => <p key={line}>{line}</p>)}
            </section>
          )}
          {!picture.live && <p className="quiet">Alerts and stories show their latest numbers, which may be from after this moment. Forecasts are not replayed.</p>}
        </>
      )}
    </main>
  );
}
