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

  async function create(url, opts) {
    const options = opts || {};
    const engineId = options.id || 'wasm';
    const engineLabel = options.label || 'WASM C 引擎';
    /* P2-12: pro opening book is a JS-side Map fetched by the worker.
     * Absent (or failed to load) -> hand-written book / search fallback.
     * May also be a Promise: the worker passes it so the book download and
     * the wasm download proceed in parallel; it is awaited here (after the
     * wasm fetch is already in flight) before the engine object is returned. */
    const proBookOpt = options.proBook || null;
    const wasmPromise = fetch(url);
    let proBook = proBookOpt;
    if (proBook && typeof proBook.then === 'function') {
      // A failed book load must never break engine creation (same policy as
      // loadProBook's own try/catch): fall back to null -> hand-written book.
      try { proBook = await proBook; } catch (e) { proBook = null; }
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
      return { success: true };
    }

    reset();
    return {
      id: engineId, label: engineLabel,
      state, boardRows, legalMoves, move, aiMove, reset, history,
      takeback, resign, settings,
      engines: () => ({
        engines: [{ id: engineId, label: engineLabel, available: true, note: '浏览器本地运行' }],
        current: engineId,
      }),
    };
  }

  root.XQ = { create };
})(typeof self !== 'undefined' ? self : globalThis);
