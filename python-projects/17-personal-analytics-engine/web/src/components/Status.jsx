export function Loading({ what }) {
  return <p className="note" role="status">Working out {what}…</p>;
}

export function ErrorNote({ error }) {
  return <p className="error" role="alert">{error.message}</p>;
}
