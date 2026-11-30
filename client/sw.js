// The service worker keeps the app shell, so the app opens offline. It never caches what a host
// says: the app keeps that itself (js/api.js), and every request to a host goes to the network.
const SHELL = "htidp-shell-v2";
const FILES = [
  "./", "index.html", "app.css", "manifest.webmanifest",
  "js/main.js", "js/api.js", "js/ui.js", "js/card.js", "js/parts.js", "js/qr.js",
  "js/jose.js", "js/keys.js", "js/seal.js", "js/keystore.js", "js/mykeys.js", "js/contactkeys.js",
  "js/screens/signin.js", "js/screens/contacts.js", "js/screens/contact.js", "js/screens/connect.js",
  "js/screens/mycard.js", "js/screens/invites.js", "js/screens/account.js",
  "js/screens/keys.js", "js/screens/sign.js", "js/screens/vouches.js", "js/screens/org.js",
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
