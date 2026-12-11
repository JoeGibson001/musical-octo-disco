// Tastebud service worker: caches the app shell so the app opens instantly and
// installs as a PWA. Videos, thumbnails and the API are never cached here.
// The server fills in the version in CACHE, so each release gets a fresh cache.

const CACHE = "tastebud-shell-__VERSION__";

const SHELL = [
  "/",
  "/manifest.webmanifest",
  "/static/css/app.css",
  "/static/js/app.js",
  "/static/js/api.js",
  "/static/js/player.js",
  "/static/js/menu.js",
  "/static/js/sheets.js",
  "/static/js/format.js",
  "/static/js/icons.js",
  "/static/js/requests.js",
  "/static/js/library.js",
  "/static/js/recipes.js",
  "/static/js/links.js",
  "/static/js/install.js",
  "/static/js/experiments.js",
  "/static/js/wear.js",
  "/static/js/stats.js",
  "/static/js/picks.js",
  "/static/icons/icon-192.png",
  "/static/icons/favicon.svg",
  "/static/icons/favicon-32.png",
];

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches
      .open(CACHE)
      .then((cache) => cache.addAll(SHELL.map((url) => new Request(url, { cache: "reload" }))))
      .then(() => self.skipWaiting()),
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches
      .keys()
      .then((keys) =>
        Promise.all(
          keys.filter((k) => k.startsWith("tastebud-shell-") && k !== CACHE).map((k) => caches.delete(k)),
        ),
      )
      .then(() => self.clients.claim()),
  );
});

self.addEventListener("fetch", (event) => {
  const request = event.request;
  if (request.method !== "GET") return;
  const url = new URL(request.url);
  if (url.origin !== self.location.origin) return;

  // The page itself: network first so a new release shows up, cache when offline.
  if (request.mode === "navigate") {
    event.respondWith(
      fetch(request).catch(() => caches.match("/").then((r) => r || Response.error())),
    );
    return;
  }

  // Static shell files: cache first (the cache is replaced on every release).
  if (url.pathname.startsWith("/static/") || url.pathname === "/manifest.webmanifest") {
    event.respondWith(caches.match(request).then((cached) => cached || fetch(request)));
  }
  // Everything else (/api, /media) goes straight to the network.
});
