/* Pikafish engine worker for the chess web app.
 * Rules/board state are delegated to the existing XQ (xq.wasm) engine;
 * AI move selection is delegated to Pikafish (WASM + NNUE) via pikafish-js.
 * Speaks the same op protocol as xq_worker.js so wasm_api.js can route to it.
 */
/* 版本号继承自本 worker 的 URL（wasm_api.js 会加 ?v=），让 xq.js / pikafish-api.js
 * 跟着一起刷新，避免 Cloudflare 的 4 小时缓存让改动看起来没生效。 */
const ASSET_VER = (function () {
  try { const m = self.location.search.match(/[?&]v=([^&]+)/); return m ? m[1] : ''; } catch (e) { return ''; }
})();
const ASSET_Q = ASSET_VER ? ('?v=' + ASSET_VER) : '';
importScripts('xq.js' + ASSET_Q, 'pikafish/pikafish-api.js' + ASSET_Q);

const XQ_ROOT = typeof self !== 'undefined' ? self : globalThis;
const XQ = XQ_ROOT.XQ;

// 棋盘（大写红 / 小写黑 / '.' 空）转 Xiangqi FEN。
// FEN 里红方必须是大写（R N B A K C P）、黑方小写；大小写即红黑，不能统一转小写，
// 否则 Pikafish 报 "Unsupported position. Incorrect number of kings."。
const PIECE_TO_FEN = {
  R: 'R', H: 'N', B: 'B', A: 'A', K: 'K', C: 'C', P: 'P',
  r: 'r', h: 'n', b: 'b', a: 'a', k: 'k', c: 'c', p: 'p',
};

// XQ's board row 0 is the RED back rank (xq_r6core.c init[0] is all positive),
// while FEN's first rank is BLACK's back rank -> emit rows bottom-up.
function boardToFen(board, side, moveCount) {
  if (!board) return null;
  const rows = [];
  for (let r = 9; r >= 0; r--) {
    let out = '', empty = 0;
    const row = board[r] || [];
    for (let c = 0; c < 9; c++) {
      const ch = row[c] || '.';
      if (ch === '.') { empty++; continue; }
      if (empty) { out += empty; empty = 0; }
      out += PIECE_TO_FEN[ch] || 'p';
    }
    if (empty) out += empty;
    rows.push(out);
  }
  const halfmove = 0;
  const fullmove = Math.floor((moveCount || 0) / 2) + 1;
  return rows.join('/') + ' ' + (side === 'black' ? 'b' : 'w') + ' - - ' + halfmove + ' ' + fullmove;
}

// UCI/ICCS bestmove (e.g. "h2e2") -> [startRow, startCol, endRow, endCol]
// ICCS file a-i (col 0-8), rank 0 = RED back rank = XQ board row 0, so row == rank.
function uciToMove(uci) {
  if (!uci || uci.length < 4) return null;
  const fc = uci.charCodeAt(0) - 97;
  const fr = uci.charCodeAt(1) - 48;
  const tc = uci.charCodeAt(2) - 97;
  const tr = uci.charCodeAt(3) - 48;
  if ([fc, fr, tc, tr].some(n => isNaN(n) || n < 0 || n > 9)) return null;
  if (fc > 8 || tc > 8) return null;
  return [fr, fc, tr, tc];
}

// XQ engine (rules) instance — one per worker, mirrors wasm-r6 behaviour.
let xq = null;
let pikafish = null;
let creating = null;
let settings = {};

// Asset URLs (js/wasm/nnue) are turned into absolute URLs by pikafish-api's
// absoluteUrl(), which resolves against `location.href` — i.e. THIS worker at
// /chess/wasm/pikafish_worker.js. The assets actually live in /chess/wasm/pikafish/,
// so every path below needs the `pikafish/` prefix. (Do NOT rely on the nested
// engine.worker.js directory: it never resolves these URLs itself.)
const ASSET_BASE = 'pikafish/';

async function ensureXQ() {
  if (!xq) {
    xq = await XQ.create('xq_r6core.wasm', { id: 'pikafish', label: 'Pikafish (NNUE)' });
  }
  return xq;
}

async function ensurePikafish(onProgress) {
  if (pikafish) return pikafish;
  if (creating) return creating;
  creating = (async () => {
    const api = XQ_ROOT.PikafishJS;
    if (!api || !api.createEngine) throw new Error('PikafishJS API not loaded');
    const base = ASSET_BASE;
    const opts = {
      build: 'single-simd',
      builds: {
        'single-simd': { js: base + 'w256-single-simd.pikafish.js', wasm: base + 'w256-single-simd.pikafish.wasm' },
        'single-nosimd': { js: base + 'w256-single-nosimd.pikafish.js', wasm: base + 'w256-single-nosimd.pikafish.wasm' },
      },
      netUrl: base + 'pikafish-w256.nnue',
      netSha256: '316da3939d66edacc730a313a1bdddb0619ad1b8158b1dc5bd8244af335c552b',
      // new Worker(url) inside a worker resolves against this worker's URL too,
      // so the same prefix applies.
      workerUrl: base + 'engine.worker.js',
      onNetProgress: function (p) {
        self.postMessage({ progress: { kind: 'net', loaded: p.loaded, total: p.total } });
      },
    };
    try {
      pikafish = await api.createEngine(opts);
    } catch (e) {
      // fallback to no-SIMD build if SIMD unsupported
      opts.build = 'single-nosimd';
      pikafish = await api.createEngine(opts);
    }
    return pikafish;
  })();
  try { return await creating; }
  finally { creating = null; }
}

self.onmessage = async function (ev) {
  const { id, op, args } = ev.data;
  const a = args || {};
  try {
    let data;
    switch (op) {
      case 'init': {
        await Promise.all([ensureXQ()]);
        self.postMessage({ id: id, ready: true });
        return;
      }
      case 'engines':
        self.postMessage({ id: id, ok: true, data: { engines: [
          { id: 'pikafish', label: 'Pikafish（NNUE，浏览器本地）', available: true },
        ], current: 'pikafish' } });
        return;
      case 'ai': {
        const eng = await ensureXQ();
        const st = eng.state();
        const fen = boardToFen(st.board, st.current_player, st.move_count);
        if (!fen) { self.postMessage({ id: id, ok: true, data: { success: false, error: 'bad board', ...st } }); return; }
        const pf = await ensurePikafish();
        const thinkMs = Math.max(100, Math.min(8000, (settings.thinking_time || 5) * 1000));
        const params = { fen: fen, movetime: thinkMs };
        const maxDepth = Number(settings.search_depth) || 0;
        if (maxDepth > 0) params.depth = maxDepth;
        const result = await pf.play(params);
        const mv = uciToMove(result.bestmove);
        if (!mv) { self.postMessage({ id: id, ok: true, data: { success: false, error: 'bad bestmove ' + result.bestmove, ...st } }); return; }
        const moved = eng.move(mv[0], mv[1], mv[2], mv[3]);
        // Surface Pikafish's own search metrics in the UI stats panel (XQ never
        // searches on this path, so its search_stats would stay all-zero).
        const li = result.lastInfo || {};
        // UCI 分是走子方视角；统一换算成「红方为正」的绝对分（xq_r6core st_score
        // 与 mini_chess best_value 同口径），直播评估条依赖这一约定。
        const rawScore = (li.score && li.score.value) || 0;
        const scoreRed = (st.current_player === 'red') ? rawScore : -rawScore;
        const stats = {
          source: 'search',
          soft: false,
          time: (result.elapsedMs || 0) / 1000,
          nodes: li.nodes || 0,
          depth: li.depth || 0,
          nps: li.nps || 0,
          score: scoreRed,
        };
        self.postMessage({ id: id, ok: true, data: { ...moved, search_stats: stats, engine: 'Pikafish (NNUE)', engine_id: 'pikafish', bestmove: result.bestmove } });
        return;
      }
      case 'eval': {
        // 只搜索不落子（直播「上帝视角」）：与 'ai' 同参数搜索，但不走 eng.move
        const eng = await ensureXQ();
        const st = eng.state();
        const fen = boardToFen(st.board, st.current_player, st.move_count);
        if (!fen) { self.postMessage({ id: id, ok: true, data: { success: false, error: 'bad board' } }); return; }
        const pf = await ensurePikafish();
        const thinkMs = Math.max(100, Math.min(8000,
          Number(a.think_ms) > 0 ? Number(a.think_ms) : (settings.thinking_time || 5) * 1000));
        const params = { fen: fen, movetime: thinkMs };
        const maxDepth = Number(settings.search_depth) || 0;
        if (maxDepth > 0) params.depth = maxDepth;
        const result = await pf.play(params);
        const li = result.lastInfo || {};
        const raw = (li.score && li.score.value) || 0;
        const mate = li.score && li.score.type === 'mate';
        const redScore = (st.current_player === 'red') ? raw : -raw;
        // 杀棋分折算成大幅值，保证评估条贴边；符号已按红方视角
        const score = mate
          ? (redScore >= 0 ? 1 : -1) * (30000 - Math.min(900, Math.abs(raw)) * 10)
          : redScore;
        const mv = uciToMove(result.bestmove);
        self.postMessage({ id: id, ok: true, data: {
          success: true,
          score: score,
          score_type: mate ? 'mate' : 'cp',
          bestmove: mv,
          bestmove_uci: result.bestmove || null,
          stats: {
            source: 'search',
            time: (result.elapsedMs || 0) / 1000,
            nodes: li.nodes || 0,
            depth: li.depth || 0,
            nps: li.nps || 0,
          },
        } });
        return;
      }
      case 'settings':
        settings = Object.assign(settings, a);
        { const eng = await ensureXQ(); if (eng.settings) eng.settings(settings); }
        data = { success: true, ...(await ensureXQ()).state() };
        break;
      case 'state':    data = (await ensureXQ()).state(); break;
      case 'legal':    data = { moves: (await ensureXQ()).legalMoves(a.row, a.col) }; break;
      case 'move':     data = (await ensureXQ()).move(a.start_row, a.start_col, a.end_row, a.end_col); break;
      case 'reset':    data = (await ensureXQ()).reset(); break;
      case 'restore': {
        // Replay an existing game (from the primary worker) into our rules engine.
        const eng = await ensureXQ();
        // Warm up Pikafish in the background as soon as the user switches to this
        // engine: the NNUE weights are 12.6MB, and the first "ai" op would otherwise
        // block silently for tens of seconds (looks like "AI never moves").
        ensurePikafish().catch(function () {});
        eng.reset();
        const moves = a.moves || [];
        for (let i = 0; i < moves.length; i++) {
          const m = moves[i];
          const r = eng.move(m[0], m[1], m[2], m[3]);
          if (!r.success) { data = { success: false, error: 'restore failed at ' + i }; break; }
        }
        if (!data) data = { success: true, ...eng.state() };
        break;
      }
      case 'takeback': data = (await ensureXQ()).takeback(a.count); break;
      case 'resign':   data = (await ensureXQ()).resign(a.player); break;
      case 'history':  data = (await ensureXQ()).history(); break;
      case 'switch_engine': data = { success: true, ...(await ensureXQ()).state() }; break;
      default: throw new Error('unsupported pikafish op: ' + op);
    }
    if (data && !data.engine_id) { data.engine = 'Pikafish (NNUE)'; data.engine_id = 'pikafish'; }
    self.postMessage({ id: id, ok: true, data: data });
  } catch (e) {
    var msg = (e && e.message) || String(e);
    if (e && e.code) msg = e.code + ': ' + msg;
    try { msg += ' | ' + JSON.stringify({ name: e && e.name, code: e && e.code, details: e && e.details }); } catch (x) {}
    self.postMessage({ id: id, ok: false, error: msg });
  }
};
