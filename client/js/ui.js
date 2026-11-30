// Small DOM helpers: an element builder, icons, sheets and toasts.

export function h(tag, attrs, ...children) {
  const el = document.createElement(tag);
  if (attrs) {
    for (const [k, v] of Object.entries(attrs)) {
      if (v === undefined || v === null || v === false) continue;
      if (k === "class") el.className = v;
      else if (k === "style" && typeof v === "object") Object.assign(el.style, v);
      else if (k.startsWith("on") && typeof v === "function") el.addEventListener(k.slice(2), v);
      else if (k === "dataset") Object.assign(el.dataset, v);
      else if (k in el && typeof v !== "string" && k !== "list") el[k] = v;
      else el.setAttribute(k, v === true ? "" : String(v));
    }
  }
  append(el, children);
  return el;
}

function append(el, children) {
  for (const c of children) {
    if (c === undefined || c === null || c === false) continue;
    if (Array.isArray(c)) append(el, c);
    else if (c instanceof Node) el.appendChild(c);
    else el.appendChild(document.createTextNode(String(c)));
  }
}

const SVG = "http://www.w3.org/2000/svg";

// Icons: 24-unit strokes, drawn here so nothing is fetched.
const PATHS = {
  contacts: "M16 19v-1.5a3.5 3.5 0 0 0-3.5-3.5h-5A3.5 3.5 0 0 0 4 17.5V19M10 11a3 3 0 1 0 0-6 3 3 0 0 0 0 6ZM20 19v-1.5a3.5 3.5 0 0 0-2.5-3.35M15.5 5.15a3 3 0 0 1 0 5.7",
  connect: "M4 4h6v6H4zM14 4h6v6h-6zM4 14h6v6H4zM14 14h2v2h-2zM18 18h2v2h-2zM14 18h2M18 14h2",
  card: "M4 6.5A1.5 1.5 0 0 1 5.5 5h13A1.5 1.5 0 0 1 20 6.5v11a1.5 1.5 0 0 1-1.5 1.5h-13A1.5 1.5 0 0 1 4 17.5zM9 12a2 2 0 1 0 0-4 2 2 0 0 0 0 4ZM6 16a3 3 0 0 1 6 0M14 10h3M14 13h3",
  invites: "M4 7l8 6 8-6M5 5h14a1 1 0 0 1 1 1v12a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V6a1 1 0 0 1 1-1Z",
  account: "M12 12a4 4 0 1 0 0-8 4 4 0 0 0 0 8ZM5 20a7 7 0 0 1 14 0",
  back: "M15 5l-7 7 7 7",
  chevron: "M9 5l7 7-7 7",
  more: "M12 6h.01M12 12h.01M12 18h.01",
  search: "M11 18a7 7 0 1 0 0-14 7 7 0 0 0 0 14ZM20 20l-4-4",
  tel: "M6.6 3.6 9 4l1.2 3.6-1.8 1.5a11 11 0 0 0 6.5 6.5l1.5-1.8L20 15l.4 2.4a2 2 0 0 1-2 2.1A16 16 0 0 1 4.5 5.6a2 2 0 0 1 2.1-2Z",
  email: "M4 7l8 6 8-6M5 5h14a1 1 0 0 1 1 1v12a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V6a1 1 0 0 1 1-1Z",
  adr: "M12 21s-7-6.2-7-11.5a7 7 0 0 1 14 0C19 14.8 12 21 12 21ZM12 12a2.5 2.5 0 1 0 0-5 2.5 2.5 0 0 0 0 5Z",
  url: "M10 14a4 4 0 0 0 5.7 0l3-3a4 4 0 0 0-5.7-5.7l-1 1M14 10a4 4 0 0 0-5.7 0l-3 3a4 4 0 0 0 5.7 5.7l1-1",
  org: "M4 20V6a1 1 0 0 1 1-1h8a1 1 0 0 1 1 1v14M14 9h5a1 1 0 0 1 1 1v10M3 20h18M8 9h2M8 13h2M8 17h2",
  "job-title": "M9 6V5a1 1 0 0 1 1-1h4a1 1 0 0 1 1 1v1M4 7h16v11a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1zM4 12h16",
  bday: "M5 21h14M6 21v-8h12v8M12 13V9M12 6.5c.8 0 1.2-.6 1.2-1.2S12 3 12 3s-1.2 1.7-1.2 2.3.4 1.2 1.2 1.2ZM6 16c2 0 2-1.5 3-1.5s1 1.5 3 1.5 2-1.5 3-1.5 1 1.5 3 1.5",
  note: "M6 4h9l4 4v12H6zM14 4v5h5M9 13h7M9 16h5",
  impp: "M5 18l-1 3 4-2a8.5 8.5 0 1 0-3-1Z",
  messages: "M4 6.5A1.5 1.5 0 0 1 5.5 5h13A1.5 1.5 0 0 1 20 6.5v8a1.5 1.5 0 0 1-1.5 1.5H10l-4 3.5V16h-.5A1.5 1.5 0 0 1 4 14.5zM8 9.5h8M8 12.5h5",
  send: "M4 12 20 4l-5 16-3-7zM12 13l8-9",
  lock: "M6 11h12v9H6zM8.5 11V8a3.5 3.5 0 0 1 7 0v3",
  nickname: "M4 12h16M4 6h16M4 18h10",
  name: "M12 12a4 4 0 1 0 0-8 4 4 0 0 0 0 8ZM5 20a7 7 0 0 1 14 0",
  other: "M5 12h.01M12 12h.01M19 12h.01",
  check: "M5 12.5l4.5 4.5L19 7.5",
  copy: "M9 9h10v10H9zM5 15V5h10",
  share: "M12 3v12M7 8l5-5 5 5M5 13v6a1 1 0 0 0 1 1h12a1 1 0 0 0 1-1v-6",
  refresh: "M20 11a8 8 0 0 0-14.3-4.8L4 8M4 4v4h4M4 13a8 8 0 0 0 14.3 4.8L20 16M20 20v-4h-4",
  plus: "M12 5v14M5 12h14",
  download: "M12 4v11M7 10l5 5 5-5M5 20h14",
  upload: "M12 16V5M7 10l5-5 5 5M5 20h14",
  close: "M6 6l12 12M18 6 6 18",
  camera: "M4 8a1 1 0 0 1 1-1h3l1.5-2h5L16 7h3a1 1 0 0 1 1 1v10a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1zM12 16a3.5 3.5 0 1 0 0-7 3.5 3.5 0 0 0 0 7Z",
  paste: "M9 5h6M9 4h6v2H9zM7 5H6a1 1 0 0 0-1 1v13a1 1 0 0 0 1 1h12a1 1 0 0 0 1-1V6a1 1 0 0 0-1-1h-1",
  edit: "M4 20h4L19 9l-4-4L4 16zM13 7l4 4",
  map: "M12 21s-7-6.2-7-11.5a7 7 0 0 1 14 0C19 14.8 12 21 12 21ZM12 12a2.5 2.5 0 1 0 0-5 2.5 2.5 0 0 0 0 5Z",
  key: "M8 15a4 4 0 1 0 0-8 4 4 0 0 0 0 8ZM11.5 11H21M18 11v3M15 11v2",
  shield: "M12 3l7 3v5c0 4.6-3 8.4-7 10-4-1.6-7-5.4-7-10V6zM8.5 12l2.5 2.5 4.5-5",
  sign: "M4 20h16M6 16l9.5-9.5a2.1 2.1 0 0 1 3 3L9 19H6z",
  warn: "M12 4 2.5 20h19zM12 10v4M12 17h.01",
  mic: "M12 15a3 3 0 0 0 3-3V6a3 3 0 0 0-6 0v6a3 3 0 0 0 3 3ZM6 11a6 6 0 0 0 12 0M12 17v4M9 21h6",
  "mic-off": "M3 3l18 18M15 10V6a3 3 0 0 0-5.7-1.3M9 9v3a3 3 0 0 0 4.6 2.5M6 11a6 6 0 0 0 9.5 4.9M18 11a6 6 0 0 1-.6 2.6M12 17v4M9 21h6",
  video: "M4 7.5A1.5 1.5 0 0 1 5.5 6h8A1.5 1.5 0 0 1 15 7.5v9a1.5 1.5 0 0 1-1.5 1.5h-8A1.5 1.5 0 0 1 4 16.5zM15 10.5l5-3v9l-5-3",
  "video-off": "M3 3l18 18M15 10.5l5-3v9l-5-3M9 6h4.5A1.5 1.5 0 0 1 15 7.5V12M15 16.5a1.5 1.5 0 0 1-1.5 1.5h-8A1.5 1.5 0 0 1 4 16.5v-9A1.5 1.5 0 0 1 5.5 6",
  hangup: "M3.5 14.5c4.7-4.7 12.3-4.7 17 0l-2 2.5-3.2-1.3-.3-2.3a9 9 0 0 0-6 0l-.3 2.3L5.5 17z",
  offline: "M3 3l18 18M8.5 16.5a5 5 0 0 1 7 0M5 13a10 10 0 0 1 4-2.4M19 13a10 10 0 0 0-2.3-1.6M2 9.5a15 15 0 0 1 5-3M22 9.5A15 15 0 0 0 11 5.1M12 20h.01",
};

export function icon(name, cls) {
  const svg = document.createElementNS(SVG, "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("fill", "none");
  svg.setAttribute("stroke", "currentColor");
  svg.setAttribute("stroke-width", "1.8");
  svg.setAttribute("stroke-linecap", "round");
  svg.setAttribute("stroke-linejoin", "round");
  svg.setAttribute("aria-hidden", "true");
  if (cls) svg.setAttribute("class", cls);
  const p = document.createElementNS(SVG, "path");
  p.setAttribute("d", PATHS[name] || PATHS.other);
  svg.appendChild(p);
  return svg;
}

// An avatar: the photo when it is https, else initials on a colour taken from the name.
export function avatar(name, photo, size) {
  const hue = [...(name || "?")].reduce((a, ch) => (a * 31 + ch.codePointAt(0)) % 360, 7);
  const el = h("span", { class: `avatar${size ? " " + size : ""}`, style: { "--hue": hue }, "aria-hidden": "true" });
  el.style.setProperty("--hue", hue);
  if (photo) {
    const img = h("img", { src: photo, alt: "", referrerpolicy: "no-referrer", loading: "lazy" });
    img.addEventListener("error", () => { img.remove(); el.textContent = initials(name); });
    el.appendChild(img);
  } else {
    el.textContent = initials(name);
  }
  return el;
}

export function initials(name) {
  const words = (name || "?").trim().split(/\s+/).filter((w) => /\p{L}|\p{N}/u.test(w));
  if (!words.length) return "?";
  const first = [...words[0]][0];
  const last = words.length > 1 ? [...words[words.length - 1]][0] : "";
  return (first + last).toUpperCase();
}

let toastTimer;
export function toast(text, kind) {
  document.querySelector(".toast")?.remove();
  clearTimeout(toastTimer);
  const el = h("div", { class: `toast${kind ? " " + kind : ""}`, role: kind === "error" ? "alert" : "status" }, text);
  document.body.appendChild(el);
  toastTimer = setTimeout(() => el.remove(), kind === "error" ? 5000 : 2600);
}

// A sheet: a modal dialog holding a form. build(form, close) fills it; resolves with the
// value close() was given, or null when dismissed.
export function sheet(title, build) {
  return new Promise((resolve) => {
    const form = h("form", { method: "dialog" });
    const dlg = h("dialog", { class: "sheet", "aria-label": title }, form);
    let value = null;
    const close = (v) => { value = v; dlg.close(); };
    form.appendChild(h("div", { class: "sheet-head" }, h("h2", null, title),
      h("button", { type: "button", class: "btn icon", "aria-label": "Close", onclick: () => close(null) }, icon("close"))));
    build(form, close);
    dlg.addEventListener("close", () => { dlg.remove(); resolve(value); });
    dlg.addEventListener("click", (e) => { if (e.target === dlg) close(null); });
    document.body.appendChild(dlg);
    dlg.showModal();
    const first = form.querySelector("input:not([type=hidden]), select, textarea");
    if (first) first.focus();
  });
}

export async function confirmSheet(title, button, danger = true) {
  return sheet(title, (form, close) => {
    form.appendChild(h("div", { class: "sheet-foot" },
      h("button", { type: "button", class: "btn", onclick: () => close(false) }, "Cancel"),
      h("button", { type: "button", class: `btn ${danger ? "danger" : "primary"}`, onclick: () => close(true) }, button)));
  });
}

export function field(label, input) {
  return h("label", { class: "field" }, h("span", null, label), input);
}

export function busy(button, fn) {
  return async (...args) => {
    if (button.getAttribute("aria-busy") === "true") return;
    button.setAttribute("aria-busy", "true");
    try { return await fn(...args); } finally { button.removeAttribute("aria-busy"); }
  };
}

// Times: "3 min ago", "in 6 days", with the full local time as a tooltip.
export function ago(iso) {
  const t = Date.parse(iso);
  if (Number.isNaN(t)) return "";
  const s = Math.round((Date.now() - t) / 1000);
  const fmt = new Intl.RelativeTimeFormat(undefined, { numeric: "auto" });
  const abs = Math.abs(s);
  const [n, unit] = abs < 45 ? [0, "second"] : abs < 3600 ? [Math.round(s / 60), "minute"]
    : abs < 86400 ? [Math.round(s / 3600), "hour"] : abs < 86400 * 45 ? [Math.round(s / 86400), "day"]
    : [Math.round(s / (86400 * 30)), "month"];
  if (unit === "second") return s >= 0 ? "just now" : "now";
  return fmt.format(-n, unit);
}

export function timeEl(iso, prefix) {
  const d = new Date(iso);
  return h("time", { datetime: iso, title: d.toLocaleString() }, prefix ? `${prefix} ${ago(iso)}` : ago(iso));
}
