import { useEffect, useRef } from "react";
import { CONFIG } from "../lib/charts.js";

// One plotly chart. plotly.js is a plain script the server sends from this computer (/vendor/plotly.min.js).
export default function Plot({ figure, label }) {
  const ref = useRef(null);
  const Plotly = window.Plotly;
  useEffect(() => {
    if (Plotly && ref.current) Plotly.react(ref.current, figure.data, figure.layout, CONFIG);
  }, [Plotly, figure]);
  useEffect(() => {
    const el = ref.current;
    return () => {
      if (window.Plotly && el) window.Plotly.purge(el);
    };
  }, []);
  if (!Plotly) {
    return <p className="note">This chart needs plotly.js, which did not load; the table below has the same numbers.</p>;
  }
  return <div ref={ref} className="plot" role="img" aria-label={label} />;
}
