export const NAMES = { wikipedia: "Wikipedia edits", bluesky: "Bluesky posts", news: "News headlines", webhook: "Your events" };
export const ORDER = ["bluesky", "wikipedia", "news", "webhook"];

export const clock = (t) => new Date(t * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
export const day = (t) => new Date(t * 1000).toLocaleDateString([], { day: "numeric", month: "short" });
export const when = (t) => `${day(t)}, ${clock(t)}`;
export const count = (n) => Math.round(n).toLocaleString();

// [epoch, events | null, seconds heard] -> [epoch, events a minute | null]. A minute only partly heard is a gap, not a dip.
export const rates = (series) => series.map(([t, n, seconds]) => [t, n === null || seconds < 55 ? null : (n * 60) / seconds]);

export const feeling = (score) => (score === null || score === undefined ? "" : score >= 0.15 ? "positive" : score <= -0.15 ? "negative" : "mixed");

export function versusUsual(t) {
  if (t.learning) return "still learning";
  return t.times === null ? "new" : `${t.times.toFixed(1)}×`;
}
