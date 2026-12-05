/* TouristSafe AI service worker — app-shell + offline fallback caching. */
'use strict';

const CACHE_VERSION = 'touristsafe-v3';
const STATIC_CACHE = `${CACHE_VERSION}-static`;
const PAGE_CACHE = `${CACHE_VERSION}-pages`;
const OFFLINE_URL = '/offline';

const PRECACHE_URLS = [
  '/offline',
  '/static/css/style.css',
  '/static/js/theme.js',
  '/static/js/app.js',
  '/static/js/pwa.js',
  '/static/manifest.webmanifest',
  '/static/icons/icon-192.png',
  '/static/icons/icon-512.png',
  '/static/icons/apple-touch-icon.png',
];

// Only public, non-sensitive pages are cached for offline navigation.
const CACHEABLE_PAGES = new Set(['/', '/offline', '/login', '/register']);

self.addEventListener('install', (event) => {
  event.waitUntil(
    caches.open(STATIC_CACHE).then((cache) =>
      Promise.allSettled(PRECACHE_URLS.map((url) => cache.add(new Request(url, { cache: 'reload' }))))
    ).then(() => self.skipWaiting())
  );
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches.keys().then((keys) =>
      Promise.all(
        keys
          .filter((key) => key !== STATIC_CACHE && key !== PAGE_CACHE)
          .map((key) => caches.delete(key))
      )
    ).then(() => self.clients.claim())
  );
});

self.addEventListener('message', (event) => {
  if (event.data && event.data.type === 'SKIP_WAITING') {
    self.skipWaiting();
  }
});

self.addEventListener('sync', (event) => {
  if (event.tag === 'touristsafe-sos-sync') {
    event.waitUntil(
      self.clients.matchAll({ type: 'window', includeUncontrolled: true }).then((clients) => {
        clients.forEach((client) => client.postMessage({ type: 'SYNC_OFFLINE_SOS' }));
      })
    );
  }
});

async function cacheFirst(request) {
  const cached = await caches.match(request);
  if (cached) return cached;
  const response = await fetch(request);
  if (response && response.ok) {
    const cache = await caches.open(STATIC_CACHE);
    cache.put(request, response.clone());
  }
  return response;
}

async function networkFirstPage(request) {
  try {
    const response = await fetch(request);
    const finalUrl = new URL(response.url || request.url);
    const cacheable = response.ok && CACHEABLE_PAGES.has(finalUrl.pathname);
    if (cacheable) {
      const cache = await caches.open(PAGE_CACHE);
      cache.put(request, response.clone());
    }
    return response;
  } catch (error) {
    const cached = await caches.match(request);
    if (cached) return cached;
    const offline = await caches.match(OFFLINE_URL);
    if (offline) return offline;
    return new Response(
      '<!doctype html><meta charset="utf-8"><title>Offline</title><body style="font-family:system-ui;background:#070708;color:#f4f4f5;padding:2rem"><h1>You are offline</h1><p>Reconnect to use TouristSafe AI. Call 112 in immediate danger.</p></body>',
      { headers: { 'Content-Type': 'text/html; charset=utf-8' }, status: 503 }
    );
  }
}

self.addEventListener('fetch', (event) => {
  const request = event.request;
  if (request.method !== 'GET') return;

  const url = new URL(request.url);
  if (url.origin !== self.location.origin) return;
  if (url.pathname.startsWith('/api/') || url.pathname.startsWith('/socket.io/')) return;
  if (url.pathname === '/health' || url.pathname === '/sw.js') return;
  // Evidence uploads and authenticated admin pages must never be cached.
  if (url.pathname.startsWith('/static/uploads/') || url.pathname.startsWith('/admin/')) return;

  if (request.mode === 'navigate') {
    event.respondWith(networkFirstPage(request));
    return;
  }

  if (url.pathname.startsWith('/static/')) {
    event.respondWith(
      cacheFirst(request).catch(async () =>
        (await caches.match(request)) ||
        new Response('', { status: 504, statusText: 'Gateway Timeout' })
      )
    );
  }
});
