/* Minimal COOP/COEP-injecting Service Worker for cross-origin isolation.
 * Registered at /chess/ scope so it controls the whole app.
 */
self.addEventListener('install', function () { self.skipWaiting(); });
self.addEventListener('activate', function (e) { e.waitUntil(self.clients.claim()); });
self.addEventListener('fetch', function (event) {
  var req = event.request;
  if (req.cache === 'only-if-cached' && req.mode !== 'same-origin') return;
  event.respondWith(
    fetch(req).then(function (resp) {
      if (!resp || resp.status === 0) return resp;
      var h = new Headers(resp.headers);
      h.set('Cross-Origin-Opener-Policy', 'same-origin');
      h.set('Cross-Origin-Embedder-Policy', 'require-corp');
      try { h.set('Cross-Origin-Resource-Policy', 'cross-origin'); } catch (e) {}
      return new Response(resp.body, {
        status: resp.status, statusText: resp.statusText, headers: h
      });
    }).catch(function (e) { console.error('[coi-sw]', e); })
  );
});
