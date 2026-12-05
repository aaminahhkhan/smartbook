// Minimal PWA Service Worker for SmartBook v2 (Phase 1).
// Caches the static UI shell so the app is installable as a PWA while keeping
// all PDF and API requests live against the local Python backend.

const CACHE_NAME = "smartbook-shell-v11";
const SHELL_ASSETS = [
  "/",
  "/static/styles.css?v=11",
  "/static/app.js?v=11",
  "/manifest.webmanifest",
  "/static/icons/icon-192.png",
  "/static/icons/icon-512.png"
];

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches.open(CACHE_NAME).then((cache) => cache.addAll(SHELL_ASSETS))
  );
  self.skipWaiting();
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys().then((keys) =>
      Promise.all(keys.filter((k) => k !== CACHE_NAME).map((k) => caches.delete(k)))
    )
  );
  self.clients.claim();
});

self.addEventListener("fetch", (event) => {
  const url = new URL(event.request.url);
  // Never cache dynamic API or PDF preview calls.
  if (url.pathname.startsWith("/api/")) {
    return;
  }
  event.respondWith(
    fetch(event.request).catch(() => caches.match(event.request))
  );
});
