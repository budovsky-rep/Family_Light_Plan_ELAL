/**
 * Service Worker (`sw.js`) for Family Vacation Planner PWA (`F32`).
 * Caches core application shell assets for offline resilience and fast mobile startup.
 */

const CACHE_NAME = 'family-vacation-planner-v36';
const STATIC_ASSETS = [
  '/',
  '/privacy.html',
  '/manifest.webmanifest',
  '/vacation-awaiting-flights.jpg',
  '/whats_new.json',
  '/src/styles/app.css',
  '/src/styles/m6_features.css',
  '/src/styles/whats_new.css',
  '/src/styles/feedback.css',
  '/src/app.js',
  '/src/m6_features.js',
  '/src/whats_new.js',
  '/src/feedback.js'
];

self.addEventListener('install', (event) => {
  event.waitUntil(
    caches.open(CACHE_NAME).then((cache) => cache.addAll(STATIC_ASSETS)).then(() => self.skipWaiting())
  );
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches.keys().then((keys) =>
      Promise.all(
        keys.map((key) => {
          if (key !== CACHE_NAME) {
            return caches.delete(key);
          }
          return null;
        })
      )
    ).then(() => self.clients.claim())
  );
});

self.addEventListener('fetch', (event) => {
  const { request } = event;
  const url = new URL(request.url);
  if (
    request.method !== 'GET' ||
    url.pathname.startsWith('/api/') ||
    url.pathname.startsWith('/admin/')
  ) {
    return;
  }
  event.respondWith(
    fetch(request)
      .then((response) => {
        const clone = response.clone();
        caches.open(CACHE_NAME).then((cache) => cache.put(request, clone));
        return response;
      })
      .catch(() => caches.match(request))
  );
});
