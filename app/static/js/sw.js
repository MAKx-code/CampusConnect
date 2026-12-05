/**
 * CampusConnect — sw.js
 * Service Worker (v1)
 *
 * Strategy:
 *  - Static assets (CSS, JS, icons):   Cache-first
 *  - /api/* routes:                    Network-only — never cached (private data)
 *  - Navigation (HTML pages):          Network-first with offline fallback
 *
 * Cache invalidation:
 *   Update CACHE_VERSION to bust the static cache on deployment.
 */

'use strict';

var CACHE_VERSION = 'v1';
var STATIC_CACHE  = 'campusconnect-static-' + CACHE_VERSION;
var OFFLINE_URL   = '/offline.html';

/* Static assets pre-cached on install */
var PRECACHE_URLS = [
  '/static/css/design-system.css',
  '/static/css/components.css',
  '/static/icons/icon-192.png',
  '/static/icons/icon-512.png',
  '/static/icons/icon-maskable.png',
  '/static/manifest.json',
  OFFLINE_URL
];

/* ------------------------------------------------------------------ */
/*  Install — pre-cache static assets                                  */
/* ------------------------------------------------------------------ */
self.addEventListener('install', function (event) {
  event.waitUntil(
    caches.open(STATIC_CACHE).then(function (cache) {
      return cache.addAll(PRECACHE_URLS);
    }).then(function () {
      return self.skipWaiting();
    })
  );
});

/* ------------------------------------------------------------------ */
/*  Activate — delete old caches                                       */
/* ------------------------------------------------------------------ */
self.addEventListener('activate', function (event) {
  event.waitUntil(
    caches.keys().then(function (keys) {
      return Promise.all(
        keys
          .filter(function (key) {
            return key !== STATIC_CACHE;
          })
          .map(function (key) {
            return caches.delete(key);
          })
      );
    }).then(function () {
      return self.clients.claim();
    })
  );
});

/* ------------------------------------------------------------------ */
/*  Fetch — route-based strategies                                     */
/* ------------------------------------------------------------------ */
self.addEventListener('fetch', function (event) {
  var request = event.request;
  var url     = new URL(request.url);

  // Only handle same-origin requests
  if (url.origin !== self.location.origin) return;

  // ---- API routes: network-only, never cache ----
  if (url.pathname.startsWith('/api/')) {
    // Let the browser handle it normally (no respondWith = pass-through)
    return;
  }

  // ---- Static assets: cache-first ----
  if (isStaticAsset(url.pathname)) {
    event.respondWith(cacheFirst(request));
    return;
  }

  // ---- Navigation (HTML): network-first with offline fallback ----
  if (request.mode === 'navigate') {
    event.respondWith(networkFirstWithOfflineFallback(request));
    return;
  }
});

/* ------------------------------------------------------------------ */
/*  Helper: is this a static asset path?                               */
/* ------------------------------------------------------------------ */
function isStaticAsset(pathname) {
  return (
    pathname.startsWith('/static/css/')    ||
    pathname.startsWith('/static/js/')     ||
    pathname.startsWith('/static/icons/')  ||
    pathname.startsWith('/static/images/') ||
    pathname === '/static/manifest.json'   ||
    /\.(woff2?|ttf|otf|eot)$/.test(pathname)
  );
}

/* ------------------------------------------------------------------ */
/*  Strategy: cache-first                                              */
/* ------------------------------------------------------------------ */
function cacheFirst(request) {
  return caches.open(STATIC_CACHE).then(function (cache) {
    return cache.match(request).then(function (cached) {
      if (cached) return cached;
      return fetch(request).then(function (response) {
        if (response && response.status === 200 && response.type === 'basic') {
          cache.put(request, response.clone());
        }
        return response;
      });
    });
  });
}

/* ------------------------------------------------------------------ */
/*  Strategy: network-first with offline fallback                      */
/* ------------------------------------------------------------------ */
function networkFirstWithOfflineFallback(request) {
  return fetch(request).catch(function () {
    return caches.open(STATIC_CACHE).then(function (cache) {
      return cache.match(OFFLINE_URL).then(function (offlinePage) {
        return offlinePage || new Response(
          '<h1>You are offline</h1><p>Please reconnect and try again.</p>',
          { headers: { 'Content-Type': 'text/html' } }
        );
      });
    });
  });
}
