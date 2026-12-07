/* Drop-in /api/* shim: WASM mode is now the default. All fetch() calls
 * from index.html are routed to the local Web Worker running xq.wasm/r6.
 * Use ?wasm=0 to fall back to the Flask backend (server-side engine).
 */
(function () {
  // WASM mode is default; ?wasm=0 falls back to Flask backend
  if (new URLSearchParams(location.search).get('wasm') === '0') {
    // Flask mode: the server only knows py/cy/evalinc. Hide the browser-only
    // engine options so users cannot POST an unknown engine_id.
    var engineSelect = document.getElementById('engine-select');
    if (engineSelect) {
      Array.prototype.slice.call(engineSelect.options).forEach(function (opt) {
        if (opt.value === 'wasm' || opt.value === 'wasm-r6') engineSelect.removeChild(opt);
      });
      // Hide engines that cannot be imported on this host (e.g. Windows-only
      // .pyd builds on Linux). Ask the server which ids are really available.
      var apiBase = (location.protocol === 'file:'
        || location.hostname === 'localhost' || location.hostname === '127.0.0.1')
        ? 'http://localhost:5000/api'
        : (location.pathname.replace(/\/$/, '') + '/api');
      fetch(apiBase + '/engines').then(function (r) { return r.json(); })
        .then(function (d) {
          (d.engines || []).forEach(function (e) {
            if (!e.available) {
              var opt = engineSelect.querySelector('option[value="' + e.id + '"]');
              if (opt) engineSelect.removeChild(opt);
            }
          });
        }).catch(function () { /* server down: keep all options */ });
    }
    return;
  }

  const worker = new Worker('wasm/xq_worker.js');
  const pending = new Map();
  const queued = [];
  let seq = 1;
  let ready = false;

  worker.onmessage = function (ev) {
    const msg = ev.data;
    if (msg.ready) {
      ready = true;
      queued.splice(0).forEach((fn) => fn());
      return;
    }
    const p = pending.get(msg.id);
    if (!p) return;
    pending.delete(msg.id);
    if (msg.ok) p.resolve(msg.data);
    else p.reject(new Error(msg.error));
  };

  worker.onerror = function (err) {
    console.error('[wasm worker]', err);
  };

  function call(op, args) {
    return new Promise(function (resolve, reject) {
      const id = seq++;
      pending.set(id, { resolve: resolve, reject: reject });
      worker.postMessage({ id: id, op: op, args: args || {} });
    });
  }

  function dispatch(path, body) {
    switch (path) {
      case 'board': return call('state');
      case 'legal_moves': return call('legal', body);
      case 'move': return call('move', body);
      case 'ai_move': return call('ai');
      case 'new_game': return call('reset');
      case 'takeback': return call('takeback', body);
      case 'resign': return call('resign', body);
      case 'history': return call('history');
      case 'settings': return call('settings', body);
      case 'engines': return call('engines');
      case 'switch_engine': return call('switch_engine', body);
      default: return Promise.reject(new Error('unsupported wasm api: ' + path));
    }
  }

  const nativeFetch = window.fetch.bind(window);
  window.fetch = function (url, opts) {
    const u = String(url);
    const marker = '/api/';
    const at = u.indexOf(marker);
    if (at < 0) return nativeFetch(url, opts);
    let body = {};
    try { body = opts && opts.body ? JSON.parse(opts.body) : {}; } catch (e) { body = {}; }
    const path = u.slice(at + marker.length).split('?')[0];
    const promise = ready
      ? dispatch(path, body)
      : new Promise(function (resolve, reject) {
          queued.push(function () { dispatch(path, body).then(resolve, reject); });
        });
    return promise.then(function (data) {
      return {
        ok: true,
        status: 200,
        json: async function () { return data; },
        text: async function () { return JSON.stringify(data); },
      };
    });
  };

  call('init').catch(function (err) { console.error('[wasm init]', err); });
  window.__CHESS_WASM__ = true;
})();
