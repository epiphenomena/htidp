// The event stream (32 section 4): fetch with the bearer token, read as server-sent events by
// hand (EventSource cannot send Authorization), and opened again each time it ends. Each notice
// is dispatched on window as "htidp:notice".

let running = null; // { host, ctl }

export function watchEvents(host) {
  if (running?.host === host) return;
  running?.ctl.abort();
  running = null;
  if (!host) return;
  const ctl = new AbortController();
  running = { host, ctl };
  loop(host, ctl.signal);
}

const sleep = (ms, signal) => new Promise((resolve) => {
  const t = setTimeout(resolve, ms);
  signal.addEventListener("abort", () => { clearTimeout(t); resolve(); }, { once: true });
});

async function loop(host, signal) {
  let retry = 1000;
  while (!signal.aborted) {
    let wait = retry;
    try {
      const owner = host.cached(host.ownerUrl) || await host.get(host.ownerUrl);
      const href = owner?.links?.events?.href;
      if (!href) return; // below level 3
      const r = await fetch(href, {
        headers: { Accept: "text/event-stream", Authorization: `Bearer ${host.acct.token}` },
        cache: "no-store", credentials: "omit", referrerPolicy: "no-referrer", signal,
      });
      if (r.status === 401 || r.status === 403 || r.status === 404) return;
      if (!r.ok || !r.body) {
        wait = 15000;
      } else {
        // 32 section 4: no history, so on each opening the screens fetch what they show.
        window.dispatchEvent(new CustomEvent("htidp:open"));
        retry = await read(r.body, signal, retry);
        wait = retry;
      }
    } catch {
      if (signal.aborted) return;
      wait = 15000; // offline, or the host is down: the 15 s poll carries on meanwhile
    }
    await sleep(Math.max(wait, 1000), signal);
  }
}

// Reads one response to its end. Answers the last retry the host asked for.
async function read(body, signal, retry) {
  const reader = body.getReader();
  const dec = new TextDecoder();
  let buf = "";
  let event = "", data = [];
  const line = (l) => {
    if (l === "") {
      if (data.length && (event === "" || event === "notice")) {
        try {
          const notice = JSON.parse(data.join("\n"));
          if (notice?.type === "notice") window.dispatchEvent(new CustomEvent("htidp:notice", { detail: notice }));
        } catch { /* not JSON: skip it */ }
      }
      event = "";
      data = [];
      return;
    }
    if (l.startsWith(":")) return;
    const i = l.indexOf(":");
    const name = i < 0 ? l : l.slice(0, i);
    let value = i < 0 ? "" : l.slice(i + 1);
    if (value.startsWith(" ")) value = value.slice(1);
    if (name === "event") event = value;
    else if (name === "data") data.push(value);
    else if (name === "retry" && /^\d+$/.test(value)) retry = Number(value);
  };
  try {
    for (;;) {
      const { value, done } = await reader.read();
      if (done || signal.aborted) break;
      buf += dec.decode(value, { stream: true });
      const parts = buf.split(/\r\n|\r|\n/);
      buf = parts.pop();
      parts.forEach(line);
    }
  } catch { /* the stream broke: open it again */ }
  return retry;
}
