/* Browser-side wrapper around the standalone xq.wasm engine.
 * Exposes the same state shape as chess_server.py's /api/* responses.
 */
(function (root) {
  'use strict';

  /* OS-backed u32 for weighted opening-book picks. Browser workers expose
   * crypto.getRandomValues; Node (test harness) falls back to
   * crypto.webcrypto.randomFillSync. Math.random is a last-resort shim only. */
  function randomU32() {
    const out = new Uint32Array(1);
    const g = (typeof globalThis !== 'undefined') ? globalThis : root;
    try {
      if (g.crypto && typeof g.crypto.getRandomValues === 'function') {
        g.crypto.getRandomValues(out);
        return out[0];
      }
      if (g.crypto && g.crypto.webcrypto && typeof g.crypto.webcrypto.randomFillSync === 'function') {
        g.crypto.webcrypto.randomFillSync(out);
        return out[0];
      }
    } catch (e) { /* fall through */ }
    if (typeof require === 'function') {
      try {
        const nc = require('crypto');
        if (nc && nc.webcrypto && typeof nc.webcrypto.randomFillSync === 'function') {
          nc.webcrypto.randomFillSync(out);
          return out[0];
        }
        if (nc && typeof nc.randomFillSync === 'function') {
          nc.randomFillSync(out);
          return out[0];
        }
      } catch (e) { /* fall through */ }
    }
    return (Math.random() * 4294967296) >>> 0;
  }

  const PIECE_CHARS = ['.', 'K', 'A', 'B', 'R', 'H', 'C', 'P', 'k', 'a', 'b', 'r', 'h', 'c', 'p'];
  const CHAR_FROM_CODE = (c) => c === 0 ? '.' : (c > 0 ? 'KABRHCP'[c - 1] : 'kabrhcp'[-c - 1]);

  /* 静态资源本地缓存：manifest.json 存各文件 SHA-256。每次启动只拉几 KB 清单
   * (no-store)，哈希命中就直接从 Cache Storage 取几 MB 的 wasm / 开局库；清单
   * 拉不到时退回本地缓存（离线可用），再退回网络。无 Cache Storage（Node 测试 /
   * 老浏览器 / file://）时行为与裸 fetch 完全一致。 */
  const CACHE_NAME = 'chess-browser-assets-v1';
  let manifestPromise = null;
  function getManifest() {
    if (!manifestPromise) {
      manifestPromise = fetch('manifest.json', { cache: 'no-store' })
        .then(function (r) { return r.ok ? r.json() : null; })
        .catch(function () { return null; });
    }
    return manifestPromise;
  }
  function assetName(url) {
    const s = String(url);
    return s.slice(s.lastIndexOf('/') + 1).split('?')[0];
  }
  async function cachedFetch(url) {
    if (typeof caches === 'undefined' || !caches || typeof caches.open !== 'function') {
      return fetch(url);
    }
    let cache;
    try { cache = await caches.open(CACHE_NAME); } catch (e) { return fetch(url); }
    let key;
    try {
      key = new URL(String(url), (typeof self !== 'undefined' && self.location) ? self.location.href : undefined).href;
    } catch (e) { key = String(url); }
    let cached = null;
    try { cached = await cache.match(key); } catch (e) {}
    const manifest = await getManifest();
    const files = manifest && manifest.files ? manifest.files : null;
    const want = files ? files[assetName(url)] : null;

    if (want && cached && cached.headers && cached.headers.get) {
      if (cached.headers.get('X-Chess-Hash') === want) return cached;
    }
    if (!files && cached) return cached;   // 清单不可用：离线也用缓存

    let res;
    try {
      res = await fetch(url, { cache: 'no-store' });
    } catch (err) {
      if (cached) return cached;
      throw err;
    }
    if (!res.ok) {
      if (cached) return cached;
      return res;
    }
    if (want) {
      try {
        const body = await res.clone().arrayBuffer();
        const headers = new Headers();
        headers.set('X-Chess-Hash', want);
        const ct = res.headers && res.headers.get && res.headers.get('Content-Type');
        if (ct) headers.set('Content-Type', ct);
        await cache.put(key, new Response(body, { status: 200, headers: headers }));
      } catch (e) { /* 写缓存失败不影响本次加载 */ }
    }
    return res;
  }

  async function create(url, opts) {
    const options = opts || {};
    const engineId = options.id || 'wasm';
    const engineLabel = options.label || 'WASM C 引擎';
    /* P2-12: pro opening book is a JS-side Map fetched by the worker.
     * Absent (or failed to load) -> hand-written book / search fallback.
     * May also be a Promise: the worker passes it so the book download and
     * the wasm download proceed in parallel; it attaches when it resolves
     * (see below) instead of blocking engine readiness. */
    const proBookOpt = options.proBook || null;
    const wasmPromise = cachedFetch(url);
    /* The pro book (books_pro.bin, ~2MB) must NOT gate engine readiness: on a
     * slow link it takes tens of seconds, during which the whole UI sits on the
     * synthetic board and every click is ignored ("can't move" complaints).
     * Instead the book attaches itself when it arrives ("book-when-ready"):
     * until then aiMove() sees proBook === null and falls back to the
     * hand-written book / plain search. A failed book load still never breaks
     * engine creation (same policy as loadProBook's own try/catch). */
    let proBook = (proBookOpt && typeof proBookOpt.then !== 'function') ? proBookOpt : null;
    if (proBookOpt && typeof proBookOpt.then === 'function') {
      proBookOpt.then(
        function (m) { proBook = m || null; },
        function () { /* keep null: hand-written book / search */ }
      );
    }
    const res = await wasmPromise;
    if (!res.ok) throw new Error('xq.wasm fetch failed: ' + res.status);
    const bytes = await res.arrayBuffer();
    const imports = {
      env: {
        now_ms: () => (typeof performance !== 'undefined' ? performance.now() : Date.now()),
      },
    };
    const result = await WebAssembly.instantiate(bytes, imports);
    const ex = result.instance.exports;
    let dv = new DataView(ex.memory.buffer);
    const SP = ex.xq_scratch();
    const view = () => {
      if (dv.buffer !== ex.memory.buffer) dv = new DataView(ex.memory.buffer);
      return dv;
    };
    const u16at = (i) => view().getUint16(SP + 2 * i, true);
    const i32at = (i) => view().getInt32(SP + 4 * i, true);

    /* P2-10: only the r6 wasm carries the hand-written opening book.
     * v1 (xq.wasm) has no such exports and keeps the frozen search path. */
    const hasBook = typeof ex.xq_book_move === 'function'
      && typeof ex.xq_book_position === 'function'
      && typeof ex.xq_book_hist === 'function';
    const BOOK_HIST = hasBook ? ex.xq_book_hist() : 0;
    const BOOK_PLY_MAX = 10;
    const PRO_BOOK_PLY_MAX = 24;

    let depth = 12;
    let thinkingTime = 5000;
    let bookThinkMs = 0;   // UI option: opening/endgame book hits also "think" this long (ms)
    let moves = [];
    let snapshots = [];

    function boardRows() {
      ex.xq_board(SP);
      const d = view();
      const rows = [];
      for (let r = 0; r < 10; r++) {
        let s = '';
        for (let c = 0; c < 9; c++) s += String.fromCharCode(d.getUint8(SP + r * 9 + c));
        rows.push(s.split(''));
      }
      return rows;
    }

    function resultCode() { return ex.xq_result(); }
    function endReason() {
      const why = ex.xq_end_reason();
      if (why === 1) return 'resign';
      if (why === 2) return ex.xq_longcheck_state() === 2 ? 'mutual_check' : 'perpetual_check';
      if (why === 3) return 'checkmate';
      if (why === 4) return 'repetition';
      if (why === 5) return '60_moves';
      if (why === 6) return 'stalemate';
      return null;
    }

    function state() {
      const rc = resultCode();
      const side = ex.xq_side() === 1 ? 'red' : 'black';
      return {
        board: boardRows(),
        current_player: side,
        game_over: rc !== 0,
        winner: rc === 0 ? null : (rc === 3 ? 'draw' : (rc === 1 ? 'red' : 'black')),
        end_reason: endReason(),
        last_move: moves.length ? moves[moves.length - 1].slice(0, 4) : null,
        move_history: moves.slice(),
        move_count: moves.length,
        in_check: !!ex.xq_in_check(ex.xq_side()),
        search_stats: stats,
        engine: engineLabel,
        engine_id: engineId,
      };
    }

    let stats = { source: 'none', soft: false, time: 0, nodes: 0, depth: 0, nps: 0 };

    function applyMove(sr, sc, er, ec, capture) {
      const cap = capture === undefined ? ex.xq_make(sr, sc, er, ec) : capture;
      moves.push([sr, sc, er, ec, cap === 0 ? '.' : CHAR_FROM_CODE(cap)]);
      snapshots.push(boardRows());
      return cap;
    }

    function legalMoves(row, col) {
      const b = boardRows();
      const piece = b[row] && b[row][col];
      const side = ex.xq_side();
      if (!piece || piece === '.' || (side === 1 ? piece === piece.toLowerCase() : piece === piece.toUpperCase())) {
        return [];
      }
      const n = ex.xq_legal_moves(row, col, SP);
      const out = [];
      for (let i = 0; i < n; i++) {
        const m = u16at(i);
        out.push({
          from: [m & 15, (m >> 4) & 15],
          to: [(m >> 8) & 15, (m >> 12) & 15],
        });
      }
      return out;
    }

    function move(sr, sc, er, ec) {
      const legal = legalMoves(sr, sc);
      if (!legal.some((m) => m.to[0] === er && m.to[1] === ec)) {
        return { success: false, error: 'Illegal move', ...state() };
      }
      applyMove(sr, sc, er, ec);
      return { success: true, captured: moves[moves.length - 1][4], ...state() };
    }

    function legalMoveExists(sr, sc, er, ec) {
      const n = ex.xq_legal_moves(sr, sc, SP);
      for (let i = 0; i < n; i++) {
        const mv = u16at(i);
        if ((mv & 15) === sr && ((mv >> 4) & 15) === sc &&
            ((mv >> 8) & 15) === er && ((mv >> 12) & 15) === ec) return true;
      }
      return false;
    }

    function aiMove() {
      if (state().game_over) return { success: false, error: 'Game is over', ...state() };
      stats = { source: 'none', soft: false, time: 0, nodes: 0, depth: 0, nps: 0 };
      let m = 0xffff;
      let usedBook = false;

      const ply = moves.length;
      const tryPro = !!(proBook && ply < PRO_BOOK_PLY_MAX);
      const tryHand = !!(hasBook && ply < BOOK_PLY_MAX);
      let packed = null;
      if (tryPro || tryHand) {
        packed = new Array(ply);
        const d = view();
        for (let i = 0; i < ply; i++) {
          const mv = moves[i];
          const h = (mv[0] | (mv[1] << 4) | (mv[2] << 8) | (mv[3] << 12)) & 0xffff;
          packed[i] = h;
          if (tryHand) d.setUint16(BOOK_HIST + 2 * i, h, true);
        }
      }

      /* P2-12: pro book first (exact packed-history prefix lookup, ply < 24). */
      if (tryPro) {
        let key = String(ply) + ':';
        for (let i = 0; i < ply; i++) key += ('0000' + packed[i].toString(16)).slice(-4);
        const cands = proBook.get(key);
        if (cands && cands.length) {
          let total = 0;
          for (let i = 0; i < cands.length; i++) total += cands[i].w;
          if (total > 0) {
            let r = randomU32() % total + 1, acc = 0, pick = -1;
            for (let i = 0; i < cands.length; i++) {
              acc += cands[i].w;
              if (r <= acc) { pick = cands[i].mv; break; }
            }
            if (pick < 0) pick = cands[cands.length - 1].mv;
            const psr = pick & 15, psc = (pick >> 4) & 15;
            const per = (pick >> 8) & 15, pec = (pick >> 12) & 15;
            /* Book lines may carry coordinate drift: never play an illegal move. */
            if (legalMoveExists(psr, psc, per, pec)) {
              stats = { source: 'pro_book', soft: false, time: 0, nodes: 0, depth: 0, nps: 0, score: 0 };
              applyMove(psr, psc, per, pec);
              return {
                success: true,
                move: { from: [psr, psc], to: [per, pec] },
                captured: moves[moves.length - 1][4],
                ...state(),
              };
            }
          }
        }
      }

      /* P2-10: hand-written book fallback (ply 0..4). */
      if (tryHand && ex.xq_book_position(ply, BOOK_HIST) >= 0) {
        m = ex.xq_book_move(ply, BOOK_HIST, randomU32());
        usedBook = (m !== 0xffff);
      }

      if (usedBook) {
        stats = { source: 'opening_book', soft: false, time: 0, nodes: 0, depth: 0, nps: 0, score: 0 };
      } else {
        m = ex.xq_ai_move_ex
          ? ex.xq_ai_move_ex(depth, thinkingTime, 1, 50, 2)   // UI path: soft time on (r6 engine_pool override)
          : ex.xq_ai_move(depth, thinkingTime);
        if (m === 0xffff) return { success: false, error: 'No legal moves', ...state() };
        ex.xq_stats(SP);
        const SOURCES = ['none', 'search', 'search_timeout', 'pro_book', 'opening_book', 'egtb:unavailable'];
        stats = {
          source: SOURCES[i32at(5)] || 'search',
          soft: !!i32at(6),
          time: i32at(2) / 1000,
          nodes: i32at(0),
          depth: i32at(1),
          nps: i32at(3),
          score: i32at(4),
        };
      }
      const sr = m & 15, sc = (m >> 4) & 15, er = (m >> 8) & 15, ec = (m >> 12) & 15;
      applyMove(sr, sc, er, ec);
      return {
        success: true,
        move: { from: [sr, sc], to: [er, ec] },
        captured: moves[moves.length - 1][4],
        ...state(),
      };
    }

    /* UI option: a book hit used to return instantly (stats.time=0). When the
     * user asks for thinking time during the book phase, wait `bookThinkMs`
     * before handing the move back so it doesn't look like a blink. Kept as a
     * separate async wrapper: the synchronous aiMove() above is still used by
     * the node diagnostics / battle scripts and must keep its timing. */
    const BOOK_THINK_SOURCES = {
      pro_book: 1, opening_book: 1, classic_book: 1, endgame: 1,
      egtb: 1, 'egtb:local': 1, 'egtb:cloud': 1,
    };
    async function aiMoveWithDelay() {
      const t0 = Date.now();
      const res = aiMove();
      const src = res && res.search_stats && res.search_stats.source;
      if (bookThinkMs > 0 && src && BOOK_THINK_SOURCES[src]) {
        await new Promise(function (resolve) { setTimeout(resolve, bookThinkMs); });
        if (res.search_stats) res.search_stats.time = (Date.now() - t0) / 1000;
      }
      return res;
    }

    /* 评估当前局面（直播「上帝视角」评估条/推荐箭头）：只搜索不落子。
     * 刻意跳过开局库分支——库命中 score 恒 0，评估条需要真实搜索分。
     * score 为红方为正的绝对分（xq_r6core st_score 同口径，见 G1 注释）。
     * 不写入 stats：state().search_stats 继续显示"上一步真实落子"的搜索。 */
    function evalOnly(args) {
      const st = state();
      if (st.game_over) return { success: false, error: 'Game is over' };
      const think = (args && args.think_ms > 0) ? args.think_ms : thinkingTime;
      const m = ex.xq_ai_move_ex
        ? ex.xq_ai_move_ex(depth, think, 1, 50, 2)
        : ex.xq_ai_move(depth, think);
      ex.xq_stats(SP);
      const SOURCES = ['none', 'search', 'search_timeout', 'pro_book', 'opening_book', 'egtb:unavailable'];
      const ev = {
        source: SOURCES[i32at(5)] || 'search',
        soft: !!i32at(6),
        time: i32at(2) / 1000,
        nodes: i32at(0),
        depth: i32at(1),
        nps: i32at(3),
        score: i32at(4),
      };
      let best = null, uci = null;
      if (m !== 0xffff) {
        const sr = m & 15, sc = (m >> 4) & 15, er = (m >> 8) & 15, ec = (m >> 12) & 15;
        best = [sr, sc, er, ec];
        uci = String.fromCharCode(97 + sc) + sr + String.fromCharCode(97 + ec) + er;
      }
      return {
        success: true,
        score: ev.score,
        score_type: 'cp',
        bestmove: best,
        bestmove_uci: uci,
        stats: ev,
      };
    }

    function reset() {
      ex.xq_reset();
      moves = [];
      snapshots = [boardRows()];
      stats = { source: 'none', soft: false, time: 0, nodes: 0, depth: 0, nps: 0 };
      return state();
    }

    function history() {
      return {
        success: true,
        move_count: moves.length,
        moves: moves.slice(),
        snapshots: snapshots.map((b, i) => ({
          board: b,
          current_player: i % 2 === 0 ? 'red' : 'black',
          last_move: i === 0 ? null : moves[i - 1].slice(0, 4),
        })),
      };
    }

    function takeback(count) {
      const n = Math.max(0, Math.min(Number(count) || 1, moves.length));
      if (n) {
        ex.xq_takeback(n);
        moves.splice(moves.length - n, n);
        snapshots.splice(snapshots.length - n, n);
      }
      return { success: true, ...state() };
    }

    function resign(player) {
      ex.xq_resign(player === 'red' ? 1 : 2);
      return { success: true, ...state() };
    }

    function settings(s) {
      if (s.search_depth) depth = Number(s.search_depth);
      if (s.thinking_time) thinkingTime = Number(s.thinking_time) * 1000;
      /* 0 disables the book-phase pause; values are in seconds from the UI. */
      if (s.book_think_time !== undefined) {
        const v = Number(s.book_think_time);
        bookThinkMs = isFinite(v) && v > 0 ? v * 1000 : 0;
      }
      return { success: true };
    }

    reset();
    return {
      id: engineId, label: engineLabel,
      state, boardRows, legalMoves, move, aiMove, aiMoveWithDelay, evalOnly, reset, history,
      takeback, resign, settings,
      engines: () => ({
        engines: [{ id: engineId, label: engineLabel, available: true, note: '浏览器本地运行' }],
        current: engineId,
      }),
    };
  }

  root.XQ = { create, cachedFetch };
})(typeof self !== 'undefined' ? self : globalThis);
