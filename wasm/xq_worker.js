/* 版本号继承自本 worker 的 URL（wasm_api.js 会加 ?v=），让 xq.js 跟着一起刷新。 */
const ASSET_VER = (function () {
  try { const m = self.location.search.match(/[?&]v=([^&]+)/); return m ? m[1] : ''; } catch (e) { return ''; }
})();
importScripts('xq.js' + (ASSET_VER ? ('?v=' + ASSET_VER) : ''));

/* Two browser engines, kept in sync on switch. Only the active one is
 * instantiated at startup; the other is created lazily on first switch
 * (see loadEngine) so page load does less work.
 * 'wasm'    -> xq.wasm        (v1 baseline)
 * 'wasm-r6' -> xq_r6core.wasm (r6 port, default)
 */
const ENGINE_SPECS = {
  'wasm': { url: 'xq.wasm', label: 'WASM C 引擎' },
  'wasm-r6': { url: 'xq_r6core.wasm', label: 'WASM R6 引擎' },
};

const engines = new Map();   // engine id -> Promise<engine>（懒创建，见 loadEngine）
let currentId = 'wasm-r6';
let currentSettings = {};

/* P2-12: pro opening book is fetched as a compact XQPB binary and parsed on
 * the JS side into a Map; it is NOT embedded in the wasm module. Any failure
 * (missing file / bad magic / truncated body) resolves to null, and xq.js
 * falls back to the hand-written book then search without crashing.
 * The promise is shared: the engine that needs the book awaits it, so the
 * book download runs in parallel with the wasm download instead of before. */
let proBookPromise = null;

function getProBook() {
  if (!proBookPromise) proBookPromise = loadProBook();
  return proBookPromise;
}

async function loadProBook() {
  try {
    const res = await XQ.cachedFetch('books_pro.bin');
    if (!res.ok) throw new Error('HTTP ' + res.status);
    const buf = await res.arrayBuffer();
    const map = parseProBook(buf);
    console.log('[pro book] loaded ' + map.size + ' positions');
    return map;
  } catch (err) {
    console.warn('[pro book] unavailable, using hand-written book / search: ' + err);
    return null;
  }
}

/* Engines are created on demand: only the active engine is instantiated at
 * startup (roughly half the cold-start work); the other is built the first
 * time the user switches to it. A failed creation is dropped from the cache
 * so a later attempt retries instead of caching the rejection. */
function loadEngine(id) {
  let p = engines.get(id);
  if (!p) {
    const spec = ENGINE_SPECS[id];
    p = XQ.create(spec.url, {
      id: id, label: spec.label, proBook: getProBook(),
    });
    p.catch(function () { if (engines.get(id) === p) engines.delete(id); });
    engines.set(id, p);
  }
  return p;
}

function parseProBook(buf) {
  const dv = new DataView(buf);
  if (buf.byteLength < 8) throw new Error('XQPB too short');
  if (dv.getUint8(0) !== 0x58 || dv.getUint8(1) !== 0x51 ||
      dv.getUint8(2) !== 0x50 || dv.getUint8(3) !== 0x42) throw new Error('XQPB bad magic');
  const n = dv.getUint32(4, true);
  const map = new Map();
  let off = 8;
  for (let r = 0; r < n; r++) {
    if (off + 2 > buf.byteLength) throw new Error('XQPB truncated at record ' + r);
    const ply = dv.getUint8(off++);
    const cnt = dv.getUint8(off++);
    if (off + 2 * ply + 4 * cnt > buf.byteLength) throw new Error('XQPB truncated body at record ' + r);
    let key = String(ply) + ':';
    for (let i = 0; i < ply; i++) {
      const h = dv.getUint16(off, true); off += 2;
      key += ('0000' + h.toString(16)).slice(-4);
    }
    const cands = new Array(cnt);
    for (let i = 0; i < cnt; i++) {
      const mv = dv.getUint16(off, true); off += 2;
      const w = dv.getUint16(off, true); off += 2;
      cands[i] = { mv: mv, w: w };
    }
    map.set(key, cands);
  }
  return map;
}

function engineList() {
  return {
    engines: Object.keys(ENGINE_SPECS).map(function (id) {
      return { id: id, label: ENGINE_SPECS[id].label, available: true, note: '浏览器本地运行' };
    }),
    current: currentId,
  };
}

/* Replay the source game into a fresh target engine so both share the exact
 * same position, move history and search settings after a switch. */
function syncInto(dst, src) {
  dst.reset();
  const moves = src.history().moves;
  for (let i = 0; i < moves.length; i++) {
    const m = moves[i];
    const res = dst.move(m[0], m[1], m[2], m[3]);
    if (!res.success) throw new Error('switch replay failed at move ' + i + ': ' + (res.error || 'unknown'));
  }
  const st = src.state();
  if (st.end_reason === 'resign') {
    dst.resign(st.winner === 'red' ? 'black' : 'red');
  }
  dst.settings(currentSettings);
}

self.onmessage = async function (ev) {
  const id = ev.data.id;
  const op = ev.data.op;
  const args = ev.data.args || {};
  try {
    if (op === 'engines') {   // 只列表，不需要引擎就绪
      self.postMessage({ id: id, ok: true, data: engineList() });
      return;
    }
    await loadEngine(currentId);
    if (op === 'init') {
      self.postMessage({ id: id, ready: true });
      return;
    }
    // engines 存的是 Promise（懒创建），必须 await 取到引擎对象本身；
    // 之前直接 engines.get() 拿到 Promise，导致 eng.state is not a function。
    const eng = await loadEngine(currentId);
    let data;
    switch (op) {
      case 'state': data = eng.state(); break;
      case 'legal': data = { moves: eng.legalMoves(args.row, args.col) }; break;
      case 'move': data = eng.move(args.start_row, args.start_col, args.end_row, args.end_col); break;
      case 'ai': data = await eng.aiMoveWithDelay(); break;   // book hits honor the book-think-time option
      case 'eval': data = eng.evalOnly(args); break;          // 只搜索不落子（直播评估条）
      case 'reset': data = eng.reset(); break;
      case 'takeback': data = eng.takeback(args.count); break;
      case 'resign': data = eng.resign(args.player); break;
      case 'history': data = eng.history(); break;
      case 'settings':
        currentSettings = Object.assign({}, args);
        eng.settings(args);
        // 已创建的其它引擎同步设置（懒创建的引擎在切换时由 syncInto 应用）；
        // 创建失败的忽略即可，不影响当前引擎。
        for (const [eid, p] of engines) {
          if (eid !== currentId) p.then(function (e) { e.settings(args); }, function () {});
        }
        data = { success: true };
        break;
      case 'switch_engine': {
        const target = args.engine_id;
        if (!Object.prototype.hasOwnProperty.call(ENGINE_SPECS, target)) {
          throw new Error('unknown engine_id: ' + target);
        }
        const wasActive = (target === currentId);
        if (!wasActive) {
          const src = await loadEngine(currentId);
          const dst = await loadEngine(target);   // 首次切换到这里才实例化
          syncInto(dst, src);
          currentId = target;
        }
        const active = await loadEngine(currentId);
        data = Object.assign({
          success: true,
          message: wasActive ? 'already active' : ('switched to ' + ENGINE_SPECS[target].label),
          already_active: wasActive,
        }, active.state());
        break;
      }
      default: throw new Error('unknown wasm op: ' + op);
    }
    self.postMessage({ id: id, ok: true, data: data });
  } catch (err) {
    self.postMessage({ id: id, ok: false, error: String((err && err.stack) || err) });
  }
};
