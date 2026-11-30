// The service worker keeps the app shell, so the app opens offline. It never caches what a host
// says: the app keeps that itself (js/api.js), and every request to a host goes to the network.
const SHELL = "htidp-shell-v4";
const FILES = [
  "./", "index.html", "app.css", "manifest.webmanifest",
  "js/main.js", "js/api.js", "js/ui.js", "js/card.js", "js/parts.js", "js/qr.js",
  "js/jose.js", "js/keys.js", "js/seal.js", "js/keystore.js", "js/mykeys.js", "js/contactkeys.js",
  "js/messages.js", "js/policy.js", "js/push.js", "js/events.js", "js/signal.js", "js/calls.js",
  "js/screens/signin.js", "js/screens/contacts.js", "js/screens/contact.js", "js/screens/connect.js",
  "js/screens/mycard.js", "js/screens/invites.js", "js/screens/account.js",
  "js/screens/keys.js", "js/screens/sign.js", "js/screens/vouches.js", "js/screens/org.js",
  "js/screens/messages.js", "js/screens/conversation.js", "js/screens/requests.js",
  "vendor/qrcode.mjs", "vendor/jsQR.js", "vendor/bip39-english.txt",
  "icons/icon.svg", "icons/icon-192.png", "icons/icon-512.png", "icons/maskable-192.png", "icons/maskable-512.png",
  "icons/apple-touch-icon.png",
];

self.addEventListener("install", (e) => {
  e.waitUntil(caches.open(SHELL).then((c) => c.addAll(FILES)).then(() => self.skipWaiting()));
});

self.addEventListener("activate", (e) => {
  e.waitUntil(caches.keys()
    .then((keys) => Promise.all(keys.filter((k) => k !== SHELL).map((k) => caches.delete(k))))
    .then(() => self.clients.claim()));
});

// The shell: network first, so a new version shows at once; the cache when offline.
self.addEventListener("fetch", (e) => {
  const url = new URL(e.request.url);
  if (e.request.method !== "GET" || url.origin !== self.location.origin) return;
  e.respondWith((async () => {
    try {
      const r = await fetch(e.request);
      if (r.ok) {
        const c = await caches.open(SHELL);
        c.put(url.pathname === new URL("./", self.location).pathname ? "./" : e.request, r.clone());
      }
      return r;
    } catch {
      const hit = await caches.match(e.request, { ignoreSearch: true });
      return hit || (e.request.mode === "navigate" ? caches.match("./") : Response.error());
    }
  })());
});

// -- push (32 section 3). A notice names a connection, not a person; the name comes from the
// map the app keeps in IndexedDB (js/push.js), so the push service never sees one.

function names() {
  return new Promise((resolve) => {
    const req = indexedDB.open("htidp-push", 1);
    req.onupgradeneeded = () => req.result.createObjectStore("kv");
    req.onerror = () => resolve(null);
    req.onsuccess = () => {
      const d = req.result;
      const get = d.transaction("kv").objectStore("kv").get("names");
      get.onsuccess = () => { d.close(); resolve(get.result || null); };
      get.onerror = () => { d.close(); resolve(null); };
    };
  });
}

self.addEventListener("push", (e) => {
  e.waitUntil((async () => {
    let n = null;
    try { n = e.data ? e.data.json() : null; } catch { n = null; }
    const map = await names();
    let title = "New message", tag = "htidp", url = "./#/m";
    if (n?.connection && n.kind === "signal") {
      // 32 section 2, 40 section 8: a call. The push says so before anything is opened.
      const who = map?.names?.[n.connection];
      title = who ? `Call from ${who}` : "Call";
      tag = `htidp-call-${n.connection}`;
      url = `./#/call/${encodeURIComponent(n.connection)}`;
    } else if (n?.connection) {
      const who = map?.names?.[n.connection];
      title = who ? `New message from ${who}` : "New message";
      tag = `htidp-${n.connection}`;
      url = `./#/m/${encodeURIComponent(n.connection)}`;
    } else if (n?.urgency === "digest" && n.count) {
      title = n.count === 1 ? "1 new message" : `${n.count} new messages`;
    } else if (n?.requests) {
      title = n.requests === 1 ? "1 new request" : `${n.requests} new requests`;
      tag = "htidp-requests";
      url = "./#/requests";
    }
    await self.registration.showNotification(title, { tag, data: { url }, icon: "icons/icon-192.png", badge: "icons/icon-192.png" });
  })());
});

self.addEventListener("notificationclick", (e) => {
  e.notification.close();
  const url = new URL(e.notification.data?.url || "./#/m", self.location).href;
  e.waitUntil((async () => {
    const wins = await self.clients.matchAll({ type: "window", includeUncontrolled: true });
    for (const w of wins) {
      if (new URL(w.url).origin === self.location.origin && "focus" in w) {
        await w.focus();
        return w.navigate ? w.navigate(url).catch(() => null) : null;
      }
    }
    return self.clients.openWindow(url);
  })());
});
