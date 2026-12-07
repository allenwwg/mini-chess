/* Main acceptance suite for the xq_r6core wasm port.
 *
 * Run: node wasm/test_r6core.mjs              (local checks only)
 *      node wasm/test_r6core.mjs --browser    (adds real-browser switch_engine smoke)
 * Outputs: test_r6core.out, test_r6core.json
 * Prerequisites for full coverage:
 *   python wasm/parity_eval.py && python wasm/parity_nodes.py && python wasm/diag_longcheck.py
 *   node wasm/parity_eval.mjs && node wasm/parity_nodes.mjs && node wasm/diag_longcheck.mjs
 *
 * Engine ids (contract): 'wasm' = v1 xq.wasm, 'wasm-r6' = xq_r6core.wasm.
 * Long-check codes (source, NOT PM doc): 0 none / 1 ongoing / 2 mutual /
 *   3 red over limit / 4 black over limit.
 */
import fs from 'node:fs';
import path from 'node:path';
import crypto from 'node:crypto';
import { spawnSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const OUT_FILE = path.join(HERE, 'test_r6core.out');
const JSON_FILE = path.join(HERE, 'test_r6core.json');
const checks = [];

function add(name, status, detail) {
  checks.push({ name, status, detail });
}

function fingerprint(file) {
  const b = fs.readFileSync(file);
  const st = fs.statSync(file);
  return {
    sha256: crypto.createHash('sha256').update(b).digest('hex'),
    size: b.length,
    mtime_utc: st.mtime.toISOString(),
    exports: WebAssembly.Module.exports(new WebAssembly.Module(b)).map((x) => x.name).sort(),
  };
}

const FP_R6 = fingerprint(path.join(HERE, 'xq_r6core.wasm'));
const FP_V1 = fingerprint(path.join(HERE, 'xq.wasm'));
add('wasm_fingerprint', 'PASS',
  'r6 sha256=' + FP_R6.sha256.slice(0, 16) + ' mtime=' + FP_R6.mtime_utc
  + ' v1 sha256=' + FP_V1.sha256.slice(0, 16));

const bytes = fs.readFileSync(path.join(HERE, 'xq_r6core.wasm'));
const instance = new WebAssembly.Instance(new WebAssembly.Module(bytes), {
  env: { now_ms: () => Number(process.hrtime.bigint() / 1000000n) },
});
const e = instance.exports;
const SP = e.xq_scratch();
const u8 = new Uint8Array(e.memory.buffer);
const u16 = new Uint16Array(e.memory.buffer);
const i32 = new Int32Array(e.memory.buffer);

const required = ['xq_reset', 'xq_board', 'xq_legal_moves', 'xq_make', 'xq_undo',
  'xq_ai_move', 'xq_perft', 'xq_stats', 'xq_result', 'xq_end_reason',
  'xq_longcheck_state', 'xq_side', 'xq_in_check', 'xq_move_count', 'xq_eval'];
const missing = required.filter((k) => typeof e[k] !== 'function');
add('exports', missing.length ? 'FAIL' : 'PASS',
  missing.length ? 'missing=' + missing.join(',') : required.length + ' exports present');

e.xq_reset();
e.xq_board(SP);
const rows = [];
for (let r = 0; r < 10; r++) rows.push(String.fromCharCode(...u8.subarray(SP + r * 9, SP + r * 9 + 9)));
const boardOk = rows[0] === 'RHBAKABHR' && rows[9] === 'rhbakabhr'
  && rows[2][1] === 'C' && rows[3][0] === 'P' && e.xq_side() === 1
  && e.xq_result() === 0 && e.xq_end_reason() === 0;
add('initial_board', boardOk ? 'PASS' : 'FAIL', 'top=' + rows[0] + ' bottom=' + rows[9]);
add('xq_eval_initial', e.xq_eval() === 0 ? 'PASS' : 'FAIL', 'xq_eval=' + e.xq_eval());

const expected = [44, 1920, 79666, 3290240];
const perft = [];
let perftOk = true;
for (let d = 1; d <= 4; d++) {
  e.xq_reset();
  const t0 = Date.now();
  const got = e.xq_perft(d);
  const ms = Date.now() - t0;
  const ok = got === expected[d - 1];
  if (!ok) perftOk = false;
  perft.push({ depth: d, got, want: expected[d - 1], ms, status: ok ? 'PASS' : 'FAIL' });
}
add('perft_d1_d4', perftOk ? 'PASS' : 'FAIL', JSON.stringify(perft));

e.xq_reset();
const n = e.xq_legal_moves(0, 0, SP);
const dst = [];
for (let i = 0; i < n; i++) dst.push([u16[SP / 2 + i] & 15, (u16[SP / 2 + i] >> 8) & 15].join(','));
dst.sort();
const legalOk = JSON.stringify(dst) === JSON.stringify(['0,1', '0,2']);
add('rook_legal_moves', legalOk ? 'PASS' : 'FAIL', 'dst=' + JSON.stringify(dst));

e.xq_reset();
e.xq_ai_move(2, 2000);
e.xq_stats(SP);
const statsRaw = [];
for (let i = 0; i < 7; i++) statsRaw.push(i32[SP / 4 + i]);
add('stats_7int_compat', statsRaw[0] > 0 ? 'PASS' : 'FAIL',
  'raw=' + JSON.stringify(statsRaw) + ' (first 5 backward compatible)');

for (const c of openingBookDirect()) add(c.name, c.status, c.detail);

async function subResults() {
  const files = [
    ['evaluate_parity', 'parity_eval_result.json'],
    ['fixed_depth_nodes', 'parity_nodes_result.json'],
    ['longcheck_parity', 'diag_longcheck_result.json'],
  ];
  for (const [name, file] of files) {
    const p = path.join(HERE, file);
    if (!fs.existsSync(p)) {
      add(name, 'INCOMPLETE', 'missing ' + file);
      continue;
    }
    try {
      const r = JSON.parse(fs.readFileSync(p, 'utf8'));
      const fp = r.wasm ? ' sha=' + String(r.wasm.sha256).slice(0, 16) : '';
      add(name, r.status || 'FAIL', JSON.stringify({
        mismatches: r.mismatches,
        rows: r.rows ? r.rows.map((x) => x.status) : undefined,
      }) + fp);
    } catch (err) {
      add(name, 'FAIL', 'bad result file: ' + String(err.message));
    }
  }
}

async function browserStatic() {
  const base = 'http://localhost:8080';
  const targets = [
    ['serve_index', base + '/index.html', null],
    ['engine_select_wasm', base + '/index.html', 'value="wasm"'],
    ['engine_select_wasm_r6', base + '/index.html', 'value="wasm-r6"'],
    ['worker_uses_r6core', base + '/wasm/xq_worker.js', 'xq_r6core.wasm'],
    ['r6core_wasm_served', base + '/wasm/xq_r6core.wasm', null],
    ['pro_book_bin_served', base + '/wasm/books_pro.bin', null],
  ];
  for (const [name, url, needle] of targets) {
    try {
      const res = await fetch(url);
      if (name === 'pro_book_bin_served') {
        const ab = await res.arrayBuffer();
        const bytes = new Uint8Array(ab);
        const magic = String.fromCharCode(...bytes.slice(0, 4));
        const ok = res.ok && magic === 'XQPB' && bytes.length === 2060794;
        add(name, ok ? 'PASS' : 'FAIL',
          'http=' + res.status + ' magic=' + magic + ' bytes=' + bytes.length);
        continue;
      }
      const txt = await res.text();
      const ok = res.ok && (needle === null || txt.indexOf(needle) >= 0);
      add(name, ok ? 'PASS' : 'FAIL', 'http=' + res.status + ' needle=' + needle);
    } catch (err) {
      add(name, 'FAIL', 'fetch error: ' + String(err.message));
    }
  }
}

function openingBookDirect() {
  const out = [];
  const addc = (name, ok, detail) => out.push({ name, status: ok ? 'PASS' : 'FAIL', detail });
  const bookExp = ['xq_book_position', 'xq_book_move', 'xq_book_hist']
    .filter((k) => typeof e[k] === 'function');
  addc('book_exports_r6', bookExp.length === 3, 'present=' + bookExp.join(','));
  const v1book = FP_V1.exports.filter((x) => /book/i.test(x));
  addc('book_exports_v1_absent', v1book.length === 0, 'v1 book exports=' + v1book.join(','));
  if (bookExp.length !== 3) return out;

  const histAddr = e.xq_book_hist();
  const setHist = (moves) => {
    for (let i = 0; i < moves.length; i++) u16[histAddr / 2 + i] = moves[i];
  };
  setHist([]);
  const p0 = e.xq_book_position(0, histAddr);
  addc('book_pos_start', p0 === 0, 'pos(0,empty)=' + p0);
  const rndCases = [[0, 0x7572], [39, 0x7572], [40, 0x1512], [109, 0x4220], [110, 0x7572]];
  let rndOk = true;
  const rndDetail = [];
  for (const [rnd, want] of rndCases) {
    const got = e.xq_book_move(0, histAddr, rnd);
    if (got !== want) rndOk = false;
    rndDetail.push(rnd + ':0x' + got.toString(16) + (got === want ? '' : '!=want'));
  }
  addc('book_rnd_determinism', rndOk, rndDetail.join(' '));

  setHist([0x7572]);
  const p1 = e.xq_book_position(1, histAddr);
  addc('book_pos_after_first', p1 === 1, 'pos(1,[0x7572])=' + p1);
  const m1 = e.xq_book_move(1, histAddr, 0);
  addc('book_move_after_first', m1 === 0x6779, 'move(1,hist,0)=0x' + m1.toString(16));
  const p5 = e.xq_book_position(5, histAddr);
  addc('book_pos_out_of_range', p5 === -1, 'pos(5,hist)=' + p5);
  return out;
}

function parseProBook(buf) {
  const dv = new DataView(buf);
  if (buf.byteLength < 8) throw new Error('XQPB too short');
  if (dv.getUint8(0) !== 0x58 || dv.getUint8(1) !== 0x51
      || dv.getUint8(2) !== 0x50 || dv.getUint8(3) !== 0x42) throw new Error('XQPB bad magic');
  const n = dv.getUint32(4, true);
  const map = new Map();
  let off = 8;
  for (let r = 0; r < n; r++) {
    const ply = dv.getUint8(off++);
    const cnt = dv.getUint8(off++);
    if (off + 2 * ply + 4 * cnt > buf.byteLength) throw new Error('XQPB truncated at record ' + r);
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

function uciToPacked(uci) {
  const sr = parseInt(uci[1], 10);
  const sc = uci.charCodeAt(0) - 97;
  const er = parseInt(uci[3], 10);
  const ec = uci.charCodeAt(2) - 97;
  return sr | (sc << 4) | (er << 8) | (ec << 12);
}

function pickByRnd(cands, rnd) {
  let total = 0;
  for (const c of cands) total += c.w;
  if (total <= 0) return cands.length ? cands[0].mv : -1;
  let r = rnd % total + 1, acc = 0;
  for (const c of cands) {
    acc += c.w;
    if (r <= acc) return c.mv;
  }
  return cands[cands.length - 1].mv;
}

function proBookRndParity() {
  const out = [];
  const addc = (name, ok, detail) => out.push({ name, status: ok ? 'PASS' : 'FAIL', detail });
  const treePath = path.join(HERE, '..', 'data', 'book_tree.json');
  if (!fs.existsSync(treePath)) {
    addc('pro_book_rnd_parity', false, 'missing data/book_tree.json');
    return out;
  }
  const buf = fs.readFileSync(path.join(HERE, 'books_pro.bin'));
  const proMap = parseProBook(buf.buffer.slice(buf.byteOffset, buf.byteOffset + buf.byteLength));
  const tree = JSON.parse(fs.readFileSync(treePath, 'utf8'));
  const keys = Object.keys(tree).filter((k) => tree[k] && Object.keys(tree[k]).length).slice(0, 9);
  const rnds = [0, 1, 41, 42, 123, 999, 123456];
  let checked = 0, bad = 0;
  for (const key of keys) {
    const ucis = key.trim() ? key.split(/\s+/) : [];
    const hist = ucis.map(uciToPacked);
    const mk = String(hist.length) + ':'
      + hist.map((h) => ('0000' + h.toString(16)).slice(-4)).join('');
    const binCands = proMap.get(mk);
    const pyCands = [];
    for (const [uci, w] of Object.entries(tree[key])) {
      const ww = parseInt(w, 10);
      if (ww > 0) pyCands.push({ mv: uciToPacked(uci), w: ww });
    }
    if (!binCands || !binCands.length || !pyCands.length) { bad++; continue; }
    for (const rnd of rnds) {
      const a = pickByRnd(binCands, rnd);
      const b = pickByRnd(pyCands, rnd);
      checked++;
      if (a !== b) bad++;
    }
  }
  addc('pro_book_rnd_parity', bad === 0 && checked > 0,
    'positions=' + keys.length + ' checks=' + checked + ' mismatches=' + bad);
  return out;
}

async function openingBookJs() {
  const out = [];
  const addc = (name, ok, detail) => out.push({ name, status: ok ? 'PASS' : 'FAIL', detail });
  const files = {
    'xq.wasm': fs.readFileSync(path.join(HERE, 'xq.wasm')),
    'xq_r6core.wasm': fs.readFileSync(path.join(HERE, 'xq_r6core.wasm')),
  };
  const oldFetch = globalThis.fetch;
  globalThis.fetch = async (url) => {
    const name = String(url).split('/').pop();
    const buf = files[name];
    if (!buf) throw new Error('unknown wasm ' + name);
    return { ok: true, status: 200,
      arrayBuffer: async () => buf.buffer.slice(buf.byteOffset, buf.byteOffset + buf.byteLength) };
  };
  try {
    await import('./xq.js');
    const XQ = globalThis.XQ;
    if (!XQ || typeof XQ.create !== 'function') throw new Error('XQ.create missing');
    const r6 = await XQ.create('xq_r6core.wasm');
    r6.reset();
    const hit = r6.aiMove();
    const hs = hit.search_stats || {};
    addc('book_js_hit_source', hs.source === 'opening_book', 'source=' + hs.source);
    addc('book_js_hit_nodes', hs.nodes === 0, 'nodes=' + hs.nodes);
    addc('book_js_hit_move', hit.success === true && !!hit.move, 'move=' + JSON.stringify(hit.move));

    const proBuf = fs.readFileSync(path.join(HERE, 'books_pro.bin'));
    const proAB = proBuf.buffer.slice(proBuf.byteOffset, proBuf.byteOffset + proBuf.byteLength);
    const proMap = parseProBook(proAB);
    addc('pro_book_bin', proMap.size === 51101, 'size=' + proMap.size + ' bytes=' + proBuf.length);
    const r6pro = await XQ.create('xq_r6core.wasm', { proBook: proMap });
    r6pro.reset();
    const proAi = r6pro.aiMove();
    const ps = proAi.search_stats || {};
    addc('pro_book_hit_source', ps.source === 'pro_book', 'source=' + ps.source);
    addc('pro_book_hit_nodes', ps.nodes === 0, 'nodes=' + ps.nodes);
    addc('pro_book_hit_move', proAi.success === true && !!proAi.move, 'move=' + JSON.stringify(proAi.move));

    const v1 = await XQ.create('xq.wasm');
    v1.reset();
    const v1ai = v1.aiMove();
    const vs = v1ai.search_stats || {};
    addc('book_js_v1_no_book', vs.source !== 'opening_book' && vs.nodes > 0,
      'source=' + vs.source + ' nodes=' + vs.nodes);

    const r6b = await XQ.create('xq_r6core.wasm');
    r6b.reset();
    const seq = [[0, 0, 1, 0], [9, 0, 8, 0], [1, 0, 2, 0], [8, 0, 7, 0], [2, 0, 3, 0]];
    for (const m of seq) r6b.move(m[0], m[1], m[2], m[3]);
    const miss = r6b.aiMove();
    const ms = miss.search_stats || {};
    addc('book_js_miss_fallback',
      miss.success === true && ms.source !== 'opening_book' && ms.nodes > 0,
      'ply=' + r6b.history().move_count + ' source=' + ms.source + ' nodes=' + ms.nodes);
  } catch (err) {
    addc('book_js_error', false, String(err.message).slice(0, 200));
  } finally {
    globalThis.fetch = oldFetch;
  }
  return out;
}

function abBin() {
  const appdata = process.env.APPDATA || '';
  const p = path.join(appdata, 'npm', 'node_modules', 'agent-browser', 'bin', 'agent-browser-win32-x64.exe');
  return fs.existsSync(p) ? p : 'agent-browser';
}

function ab(args) {
  const r = spawnSync(abBin(), args, { encoding: 'utf8', timeout: 120000 });
  return { status: r.status, out: String(r.stdout || ''), err: String(r.stderr || '') };
}

function abEval(expr) {
  const r = ab(['eval', expr]);
  if (r.status !== 0) throw new Error('agent-browser eval failed: ' + r.err.slice(0, 300));
  let v = r.out.trim();
  for (let i = 0; i < 2; i++) {
    if (typeof v !== 'string') break;
    try { v = JSON.parse(v); } catch (err) { break; }
  }
  return v;
}

const SMOKE_EXPR = `(async function(){
  const g = async function(p){ return await (await fetch('/api/'+p)).json(); };
  const pst = async function(path, body){
    return await (await fetch('/api/'+path, {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)})).json();
  };
  var r = {};
  var engines = await g('engines');
  r.engine_ids = engines.engines.map(function(x){return x.id;});
  r.engine_current = engines.current;
  var b0 = await g('board');
  r.board0_id = b0.engine_id;
  await pst('move', {start_row:2,start_col:7,end_row:5,end_col:7});
  var before = await g('board');
  r.before_moves = before.move_count;
  r.before_top = before.board[0].join('');
  var sw = await pst('switch_engine', {engine_id:'wasm-r6'});
  r.sw_success = sw.success;
  r.sw_state_id = sw.engine_id;
  r.already_active = sw.already_active;
  var after = await g('board');
  r.after_id = after.engine_id;
  r.after_moves = after.move_count;
  r.after_top = after.board[0].join('');
  r.migrated = (r.before_moves === r.after_moves && r.before_top === r.after_top);
  var sw2 = await pst('switch_engine', {engine_id:'wasm'});
  r.sw2_success = sw2.success;
  r.back_id = sw2.engine_id;
  var b2 = await g('board');
  r.board2_id = b2.engine_id;
  await pst('switch_engine', {engine_id:'wasm-r6'});
  var ai = await pst('ai_move', {});
  r.ai_success = ai.success;
  r.ai_nodes = ai.search_stats ? ai.search_stats.nodes : 0;
  r.ai_engine = ai.engine_id;
  r.ai_source = ai.search_stats ? ai.search_stats.source : 'none';
  return JSON.stringify(r);
})()`;

async function browserSwitchSmoke() {
  try {
    ab(['open', 'http://localhost:8080/?wasm=1']);
    ab(['wait', '--load', 'load']);
    const r = abEval(SMOKE_EXPR);
    if (!r || typeof r !== 'object') throw new Error('smoke returned non-object: ' + String(r).slice(0, 200));
    const ids = r.engine_ids || [];
    add('smoke_engines_list',
      ids.indexOf('wasm') >= 0 && ids.indexOf('wasm-r6') >= 0 ? 'PASS' : 'FAIL',
      'ids=' + JSON.stringify(ids) + ' current=' + r.engine_current);
    add('smoke_switch_to_r6',
      r.sw_success === true && r.sw_state_id === 'wasm-r6' ? 'PASS' : 'FAIL',
      'success=' + r.sw_success + ' state_id=' + r.sw_state_id + ' already_active=' + r.already_active);
    add('smoke_board_after_switch', r.after_id === 'wasm-r6' ? 'PASS' : 'FAIL',
      'board.engine_id=' + r.after_id);
    add('smoke_state_migration', r.migrated === true ? 'PASS' : 'FAIL',
      'before_moves=' + r.before_moves + ' after_moves=' + r.after_moves
      + ' before_top=' + r.before_top + ' after_top=' + r.after_top);
    add('smoke_switch_back',
      r.sw2_success === true && r.back_id === 'wasm' && r.board2_id === 'wasm' ? 'PASS' : 'FAIL',
      'success=' + r.sw2_success + ' sw2_id=' + r.back_id + ' board_id=' + r.board2_id);
    add('smoke_ai_stats',
      r.ai_success === true && r.ai_source === 'opening_book' && r.ai_nodes === 0
      && r.ai_engine === 'wasm-r6' ? 'PASS' : 'FAIL',
      'success=' + r.ai_success + ' source=' + r.ai_source + ' nodes=' + r.ai_nodes
      + ' engine=' + r.ai_engine);
  } catch (err) {
    add('smoke_browser', 'FAIL', 'error: ' + String(err.message).slice(0, 250));
  } finally {
    ab(['close']);
  }
}

async function main() {
  await subResults();
  for (const c of await openingBookJs()) add(c.name, c.status, c.detail);
  await browserStatic();
  if (process.argv.indexOf('--browser') >= 0) await browserSwitchSmoke();
  const failed = checks.filter((c) => c.status === 'FAIL');
  const incomplete = checks.filter((c) => c.status === 'INCOMPLETE');
  const status = failed.length ? 'FAIL' : (incomplete.length ? 'INCOMPLETE' : 'PASS');
  const result = {
    test: 'test_r6core',
    status,
    generated_utc: new Date().toISOString(),
    wasm: { r6: FP_R6, v1: FP_V1 },
    checks,
    perft,
    stats_raw: statsRaw,
  };
  fs.writeFileSync(JSON_FILE, JSON.stringify(result, null, 2), 'ascii');
  const lines = ['r6core acceptance suite: ' + status];
  for (const c of checks) lines.push(c.status + ' ' + c.name + ' ' + c.detail);
  lines.push('json=' + JSON_FILE);
  const txt = lines.join('\n') + '\n';
  fs.writeFileSync(OUT_FILE, txt, 'ascii');
  process.stdout.write(txt);
  process.exitCode = failed.length ? 1 : 0;
}

main().catch((err) => {
  const txt = 'r6core acceptance suite: ERROR\n' + String((err && err.stack) || err) + '\n';
  fs.writeFileSync(OUT_FILE, txt, 'ascii');
  process.stdout.write(txt);
  process.exitCode = 2;
});
