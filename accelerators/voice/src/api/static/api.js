/** Requests to our own API, and the two WebSockets. */

export async function api(method, path, body) {
  const headers = { "x-voice-page": "1", ...(body && { "content-type": "application/json" }) };
  const response = await fetch(`/api${path}`, { method, headers, body: body && JSON.stringify(body) }).catch(() => {
    throw new Error("The call center can't be reached. Check your connection.");
  });
  if (response.status === 401) {
    location.assign(`/.auth/login/aad?post_login_redirect_uri=${encodeURIComponent(location.pathname + location.search)}`);
    throw new Error("You need to sign in again.");
  }
  const data = response.status === 204 ? null : await response.json().catch(() => null);
  if (!response.ok) {
    const message = data?.detail ?? `The call center answered with error ${response.status}.`;
    throw Object.assign(new Error(message), { status: response.status });
  }
  return data;
}

const LATE = 96 * 1024;  // two seconds of audio still waiting to be sent: after that, new audio is dropped

/** Opens a socket. JSON messages go to `on[type]`, audio to `on.audio`, and `on.closed(code)` is called once at the end. */
export function connect(path, on) {
  const url = new URL(`/ws${path}`, location.href);
  url.protocol = url.protocol.replace("http", "ws");
  const socket = new WebSocket(url);
  socket.binaryType = "arraybuffer";
  socket.onopen = () => on.opened?.();
  socket.onclose = ({ code }) => on.closed?.(code);
  socket.onmessage = ({ data }) => {
    if (typeof data !== "string") return on.audio?.(data);
    const { type, ...message } = JSON.parse(data);
    on[type]?.(message);
  };
  const ready = () => socket.readyState === WebSocket.OPEN;
  return {
    /** Returns false when it couldn't be sent, because the socket isn't open yet or not anymore. */
    send: (type, fields) => {
      if (ready()) socket.send(JSON.stringify({ type, ...fields }));
      return ready();
    },
    audio: (pcm) => ready() && socket.bufferedAmount < LATE && socket.send(pcm),
    close: () => socket.close(),
  };
}
