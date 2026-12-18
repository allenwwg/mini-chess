/* Drop-in /api/* shim: WASM mode is now the default. All fetch() calls
 * from index.html are routed to local Web Workers (self-hosted engines).
 * Use ?wasm=0 to fall back to the Flask backend (server-side engine).
 *
 * Workers:
 *   - xq_worker.js       self-developed WASM engines (wasm / wasm-r6)
 *   - pikafish_worker.js Pikafish (WASM + NNUE) via pikafish-js
 */
(function () {
  var isFlaskMode = new URLSearchParams(location.search).get('wasm') === '0';
  // 去掉末尾文件名再取目录：live.html 与 index.html 共用本 shim，
  // pathname '/chess/live.html' -> '/chess'、'/' -> ''、'/chess/' -> '/chess'。
  var base = (location.pathname.replace(/\/[^/]*$/, '').replace(/\/$/, ''));

  // 资源版本号：继承自 index.html 的 <script src="wasm/wasm_api.js?v=...">。
  // 单点维护 —— 改 index.html 一处，worker 与 worker 内部的 importScripts
  // 全部跟着换 URL，绕开 Cloudflare 的 4 小时 Browser Cache TTL。
  var ASSET_VER = (function () {
    try {
      var s = document.currentScript && document.currentScript.src;
      if (s) { var m = s.match(/[?&]v=([^&]+)/); if (m) return m[1]; }
    } catch (e) {}
    return '';
  })();
  var ASSET_Q = ASSET_VER ? ('?v=' + ASSET_VER) : '';

  if (isFlaskMode) {
    // Flask mode: the server only knows py/cy/evalinc. Hide browser-only engines.
    var engineSelect = document.getElementById('engine-select');
    if (engineSelect) {
      Array.prototype.slice.call(engineSelect.options).forEach(function (opt) {
        if (opt.value === 'wasm' || opt.value === 'wasm-r6' || opt.value === 'pikafish') {
          engineSelect.removeChild(opt);
        }
      });
      var apiBase = (location.protocol === 'file:'
        || location.hostname === 'localhost' || location.hostname === '127.0.0.1')
        ? 'http://localhost:5000/api' : (base + '/api');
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

  // COI service worker is loaded statically in index.html <head> so it runs
  // early enough; Pikafish needs crossOriginIsolated for SharedArrayBuffer.

  // ---- Worker manager: primary (self WASM) + optional Pikafish ----
  var pending = new Map();
  var seq = 1;
  var activeWorker = null;
  var activeKind = 'wasm';       // 'wasm' | 'pikafish'
  var readyWorkers = new Set();
  var initSent = new Set();
  var workerQueues = {};         // kind -> pending dispatches until ready

  function makeWorker(kind) {
    var url = kind === 'pikafish'
      ? base + '/wasm/pikafish_worker.js' + ASSET_Q
      : base + '/wasm/xq_worker.js' + ASSET_Q;
    var w = new Worker(url);
    w.onmessage = function (ev) {
      var msg = ev.data;
      if (msg.ready) {
        readyWorkers.add(kind);
        (workerQueues[kind] || []).splice(0).forEach(function (fn) { fn(); });
        return;
      }
      if (msg.progress) {
        try { window.dispatchEvent(new CustomEvent('wasm-progress', { detail: msg.progress })); } catch (e) {}
        return;
      }
      var p = pending.get(msg.id);
      if (!p) return;
      pending.delete(msg.id);
      if (msg.ok) p.resolve(msg.data);
      else p.reject(new Error(msg.error || 'worker error'));
    };
    w.onerror = function (err) { reportWasmError((err && err.message) || (kind + ' worker 错误')); };
    return w;
  }

  function getWorker(kind) {
    if (kind === 'wasm' && !activeWorker) activeWorker = makeWorker('wasm');
    if (kind === 'pikafish' && !pikafishWorker) pikafishWorker = makeWorker('pikafish');
    return kind === 'pikafish' ? pikafishWorker : activeWorker;
  }
  var pikafishWorker = null;

  function callOn(kind, op, args) {
    var w = getWorker(kind);
    return new Promise(function (resolve, reject) {
      var id = seq++;
      pending.set(id, { resolve: resolve, reject: reject });
      var job = function () { w.postMessage({ id: id, op: op, args: args || {} }); };
      if (readyWorkers.has(kind)) job();
      else {
        (workerQueues[kind] = workerQueues[kind] || []).push(job);
        // kick off init once per worker
        if (!initSent.has(kind)) {
          initSent.add(kind);
          w.postMessage({ id: seq++, op: 'init', args: {} });
        }
      }
    });
  }
  function call(op, args) { return callOn(activeKind, op, args); }

  function reportWasmError(msg) {
    window.__wasmError = msg;
    try { window.dispatchEvent(new Event('wasm-error')); } catch (e) {}
  }

  function dispatch(path, body) {
    switch (path) {
      case 'board': return call('state');
      case 'legal_moves': return call('legal', body);
      case 'move': return call('move', body);
      case 'ai_move': return call('ai');
      // 大师库选谱在服务端（数据只在服务器）；把本地历史送过去取着法，
      // 再由本地引擎落子，避免 WASM 与服务端棋盘状态分叉。
      case 'master_move':
        return call('history').then(function (h) {
          return nativeFetch((base || '') + '/api/master_move', {
            method: 'POST', credentials: 'same-origin',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
              mode: (body && body.mode) || 'random',
              pool: (body && body.pool) || 'master',
              moves: (h && h.moves) || [],
              think: (body && body.think) || 0,
              commit: false,
            }),
          }).then(function (r) { return r.json(); }).then(function (d) {
            if (!d || !d.success || !d.move) return d;
            var m = d.move;
            return call('move', {
              start_row: m.from[0], start_col: m.from[1],
              end_row: m.to[0], end_col: m.to[1],
            }).then(function (local) {
              return Object.assign({}, local || {}, {
                success: true, move: m, captured: d.captured,
                book: d.book, book_index: d.book_index,
                search_stats: d.search_stats || (local && local.search_stats),
              });
            });
          });
        });
      case 'eval': return call('eval', body);   // 只搜索不落子（直播评估条/推荐箭头）
      case 'new_game': return call('reset');
      case 'takeback': return call('takeback', body);
      case 'resign': return call('resign', body);
      // 协商和棋是服务端会话层功能（WASM worker 无对应 op）：走原生 fetch 带会话 cookie
      case 'draw': return nativeFetch((base || '') + '/api/draw', {
        method: 'POST', credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body || {}),
      }).then(function (r) { return r.json(); });
      case 'history': return call('history');
      case 'settings': return call('settings', body);
      case 'engines':
        return callOn('wasm', 'engines').then(function (d) {
          var list = (d && d.engines) || [];
          if (!list.some(function (e) { return e.id === 'pikafish'; })) {
            list.push({ id: 'pikafish', label: 'Pikafish（NNUE，浏览器本地）', available: true });
          }
          return { engines: list, current: activeKind === 'pikafish' ? 'pikafish' : (d && d.current) };
        });
      case 'switch_engine': {
        var target = (body && body.engine_id) || '';
        if (target === 'pikafish') {
          if (activeKind === 'pikafish') return call('state');
          // snapshot current game from primary worker, then restore into pikafish worker
          return callOn('wasm', 'history').then(function (h) {
            var moves = (h && h.moves) || [];
            return callOn('pikafish', 'restore', { moves: moves }).then(function (st) {
              activeKind = 'pikafish';
              try { window.dispatchEvent(new Event('engine-changed')); } catch (e) {}
              return Object.assign({ success: true, message: '已切换到 Pikafish（NNUE）' }, st);
            });
          });
        }
        // switching back to a self-hosted engine
        activeKind = 'wasm';
        if (target && target !== 'wasm-r6' && target !== 'wasm') {
          return callOn('wasm', 'switch_engine', { engine_id: target });
        }
        return callOn('wasm', 'state');
      }
      default: return Promise.reject(new Error('unsupported wasm api: ' + path));
    }
  }

  var nativeFetch = window.fetch.bind(window);
  window.fetch = function (url, opts) {
    var u = String(url);
    var marker = '/api/';
    var at = u.indexOf(marker);
    if (at < 0) return nativeFetch(url, opts);
    var body = {};
    try { body = opts && opts.body ? JSON.parse(opts.body) : {}; } catch (e) { body = {}; }
    var path = u.slice(at + marker.length).split('?')[0];
    return dispatch(path, body).then(function (data) {
      return {
        ok: true, status: 200,
        json: async function () { return data; },
        text: async function () { return JSON.stringify(data); },
      };
    });
  };

  // Kick off primary worker init so the board is ready immediately.
  callOn('wasm', 'init').catch(function (err) {
    console.error('[wasm init]', err);
    reportWasmError((err && err.message) || '引擎初始化失败');
  });
  window.__CHESS_WASM__ = true;
})();
