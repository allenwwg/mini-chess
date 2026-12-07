importScripts('xq.js');

/* Both browser engines are instantiated once and kept in sync on switch.
 * 'wasm'    -> xq.wasm        (v1 baseline)
 * 'wasm-r6' -> xq_r6core.wasm (r6 port)
 */
const ENGINE_SPECS = {
  'wasm': { url: 'xq.wasm', label: 'WASM C 引擎' },
  'wasm-r6': { url: 'xq_r6core.wasm', label: 'WASM R6 引擎' },
};

const engines = new Map();
let currentId = 'wasm-r6';
let initPromise = null;
let currentSettings = {};

/* P2-12: pro opening book is fetched as a compact XQPB binary and parsed on
 * the JS side into a Map; it is NOT embedded in the wasm module. Any failure
 * (missing file / bad magic / truncated body) leaves proBook = null, and
 * xq.js falls back to the hand-written book then search without crashing. */
let proBook = null;
let proBookAttempted = false;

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

async function loadProBook() {
  if (proBookAttempted) return;
  proBookAttempted = true;
  try {
    const res = await fetch('books_pro.bin');
    if (!res.ok) throw new Error('HTTP ' + res.status);
    const buf = await res.arrayBuffer();
    proBook = parseProBook(buf);
    console.log('[pro book] loaded ' + proBook.size + ' positions');
  } catch (err) {
    console.warn('[pro book] unavailable, using hand-written book / search: ' + err);
    proBook = null;
  }
}

async function ensureAll() {
  if (!initPromise) {
    initPromise = (async function () {
      await loadProBook();
      for (const id of Object.keys(ENGINE_SPECS)) {
        const spec = ENGINE_SPECS[id];
        engines.set(id, await XQ.create(spec.url, {
          id: id, label: spec.label, proBook: proBook,
        }));
      }
    })();
  }
  return initPromise;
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
    await ensureAll();
    if (op === 'init') {
      self.postMessage({ id: id, ready: true });
      return;
    }
    let data;
    switch (op) {
      case 'state': data = engines.get(currentId).state(); break;
      case 'legal': data = { moves: engines.get(currentId).legalMoves(args.row, args.col) }; break;
      case 'move': data = engines.get(currentId).move(args.start_row, args.start_col, args.end_row, args.end_col); break;
      case 'ai': data = engines.get(currentId).aiMove(); break;
      case 'reset': data = engines.get(currentId).reset(); break;
      case 'takeback': data = engines.get(currentId).takeback(args.count); break;
      case 'resign': data = engines.get(currentId).resign(args.player); break;
      case 'history': data = engines.get(currentId).history(); break;
      case 'settings':
        currentSettings = Object.assign({}, args);
        for (const e of engines.values()) e.settings(args);
        data = { success: true };
        break;
      case 'engines': data = engineList(); break;
      case 'switch_engine': {
        const target = args.engine_id;
        if (!Object.prototype.hasOwnProperty.call(ENGINE_SPECS, target)) {
          throw new Error('unknown engine_id: ' + target);
        }
        const src = engines.get(currentId);
        const wasActive = (target === currentId);
        if (!wasActive) {
          const dst = engines.get(target);
          syncInto(dst, src);
          currentId = target;
        }
        data = Object.assign({
          success: true,
          message: wasActive ? 'already active' : ('switched to ' + ENGINE_SPECS[target].label),
          already_active: wasActive,
        }, engines.get(currentId).state());
        break;
      }
      default: throw new Error('unknown wasm op: ' + op);
    }
    self.postMessage({ id: id, ok: true, data: data });
  } catch (err) {
    self.postMessage({ id: id, ok: false, error: String((err && err.stack) || err) });
  }
};
