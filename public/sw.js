// Quick Shuttle service worker — caches the static app shell so the site loads
// instantly on repeat visits and shows something useful when offline.
// API calls (/api/*) always go to the network — never cached, since booking,
// seat, and payment data must always be fresh.

const CACHE_NAME = 'quick-shuttle-v4';
const APP_SHELL = [
  '/', '/index.html',
  '/customer/index.html', '/customer/search.html', '/customer/trip.html',
  '/customer/parcel.html', '/customer/track.html', '/customer/receipt.html',
  '/customer/about.html', '/customer/contact.html',
  '/customer/customer.js',
  '/css/style.css', '/js/app.js',
  '/favicon.ico', '/favicon-16x16.png', '/favicon-32x32.png',
  '/apple-touch-icon.png', '/logo.png', '/site.webmanifest',
];

self.addEventListener('install', (event) => {
  event.waitUntil(
    caches.open(CACHE_NAME)
      .then((cache) => cache.addAll(APP_SHELL))
      .then(() => self.skipWaiting())
  );
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches.keys().then((names) =>
      Promise.all(names.filter((n) => n !== CACHE_NAME).map((n) => caches.delete(n)))
    ).then(() => self.clients.claim())
  );
});

self.addEventListener('fetch', (event) => {
  const { request } = event;
  if (request.method !== 'GET') return;

  const url = new URL(request.url);
  // Never cache API calls or the M-Pesa callback — always hit the network.
  if (url.pathname.startsWith('/api/')) return;

  // App shell / static assets: cache-first, falling back to network, and
  // caching whatever we fetch so it's there next time.
  event.respondWith(
    caches.match(request).then((cached) => {
      if (cached) return cached;
      return fetch(request)
        .then((res) => {
          if (res.ok && url.origin === self.location.origin) {
            const copy = res.clone();
            caches.open(CACHE_NAME).then((cache) => cache.put(request, copy));
          }
          return res;
        })
        .catch(() => cached);
    })
  );
});
