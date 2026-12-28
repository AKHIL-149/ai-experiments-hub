export async function getJson(url) {
  const reply = await fetch(url);
  if (!reply.ok) throw new Error(`the dashboard server answered ${reply.status}`);
  return reply.json();
}

// Keeps a socket open, reconnecting after a drop. Returns a function that closes it for good.
export function follow(onMessage, onState, make = (url) => new WebSocket(url), wait = 2000) {
  let socket, timer;
  let stopped = false;
  const open = () => {
    socket = make(`${window.location.protocol === "https:" ? "wss" : "ws"}://${window.location.host}/ws`);
    socket.onopen = () => onState(true);
    socket.onmessage = (event) => onMessage(JSON.parse(event.data));
    socket.onclose = () => {
      if (stopped) return;
      onState(false);
      timer = setTimeout(open, wait);
    };
  };
  open();
  return () => {
    stopped = true;
    clearTimeout(timer);
    socket.close();
  };
}
