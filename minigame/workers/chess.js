/* 抖音小游戏 Worker：TTWebAssembly 引擎 + 消息协议。
 * 基于 wasm/xq.js 的 create() 裁剪而来：去掉 fetch / Cache / proBook，
 * 改用 TTWebAssembly.instantiate(包内 .wasm.br)。
 * 注意：抖音 Worker 全局对象是 worker，接收用 worker.onMessage（大写 M）。 */
'use strict';

var CTX = (typeof worker !== 'undefined') ? worker
        : (typeof self !== 'undefined') ? self : {};
var engine = null;
var curSettings = { depth: 8, think: 1.0, bookThink: 0 };

function nowMs() {
  return (typeof performance !== 'undefined' && performance.now)
    ? performance.now() : Date.now();
}
function randomU32() { return (Math.random() * 4294967296) >>> 0; }
function CHAR_FROM_CODE(c) {
  return c === 0 ? '.' : (c > 0 ? 'KABRHCP'[c - 1] : 'kabrhcp'[-c - 1]);
}

async function boot() {
  if (typeof TTWebAssembly === 'undefined') {
    throw new Error('TTWebAssembly unavailable; need base library >= 3.7.0.0');
  }
  var source = await TTWebAssembly.instantiate('wasm/xq_r6core.wasm.br', {
    env: { now_ms: nowMs }
  });
  engine = makeEngine(source.instance.exports);
  engine.settings(curSettings);
  return engine;
}

function makeEngine(ex) {
  var SP = ex.xq_scratch();
  var dv = new DataView(ex.memory.buffer);
  function view() {
    if (dv.buffer !== ex.memory.buffer) dv = new DataView(ex.memory.buffer);
    return dv;
  }
  function u16at(i) { return view().getUint16(SP + 2 * i, true); }
  function i32at(i) { return view().getInt32(SP + 4 * i, true); }

  var hasBook = typeof ex.xq_book_move === 'function'
    && typeof ex.xq_book_position === 'function'
    && typeof ex.xq_book_hist === 'function';
  var BOOK_HIST = hasBook ? ex.xq_book_hist() : 0;
  var BOOK_PLY_MAX = 10;

  var depth = 8;
  var thinkingTime = 1000;
  var bookThinkMs = 0;
  var moves = [];
  var snapshots = [];
  var stats = { source: 'none', time: 0, nodes: 0, depth: 0, nps: 0 };

  function boardRows() {
    ex.xq_board(SP);
    var d = view();
    var rows = [];
    for (var r = 0; r < 10; r++) {
      var s = '';
      for (var c = 0; c < 9; c++) s += String.fromCharCode(d.getUint8(SP + r * 9 + c));
      rows.push(s.split(''));
    }
    return rows;
  }
  function resultCode() { return ex.xq_result(); }
  function endReason() {
    var why = ex.xq_end_reason();
    if (why === 1) return 'resign';
    if (why === 2) return ex.xq_longcheck_state() === 2 ? 'mutual_check' : 'perpetual_check';
    if (why === 3) return 'checkmate';
    if (why === 4) return 'repetition';
    if (why === 5) return '60_moves';
    if (why === 6) return 'stalemate';
    return null;
  }
  function state() {
    var rc = resultCode();
    return {
      board: boardRows(),
      current_player: ex.xq_side() === 1 ? 'red' : 'black',
      game_over: rc !== 0,
      winner: rc === 0 ? null : (rc === 3 ? 'draw' : (rc === 1 ? 'red' : 'black')),
      end_reason: endReason(),
      last_move: moves.length ? moves[moves.length - 1].slice(0, 4) : null,
      move_count: moves.length,
      in_check: !!ex.xq_in_check(ex.xq_side()),
      search_stats: stats,
    };
  }
  function applyMove(sr, sc, er, ec, capture) {
    var cap = capture === undefined ? ex.xq_make(sr, sc, er, ec) : capture;
    moves.push([sr, sc, er, ec, cap === 0 ? '.' : CHAR_FROM_CODE(cap)]);
    snapshots.push(boardRows());
    return cap;
  }
  function legalMoves(row, col) {
    var b = boardRows();
    var piece = b[row] && b[row][col];
    var side = ex.xq_side();
    if (!piece || piece === '.' ||
        (side === 1 ? piece === piece.toLowerCase() : piece === piece.toUpperCase())) {
      return [];
    }
    var n = ex.xq_legal_moves(row, col, SP);
    var out = [];
    for (var i = 0; i < n; i++) {
      var m = u16at(i);
      out.push({ from: [m & 15, (m >> 4) & 15], to: [(m >> 8) & 15, (m >> 12) & 15] });
    }
    return out;
  }
  function legalMoveExists(sr, sc, er, ec) {
    var n = ex.xq_legal_moves(sr, sc, SP);
    for (var i = 0; i < n; i++) {
      var mv = u16at(i);
      if ((mv & 15) === sr && ((mv >> 4) & 15) === sc &&
          ((mv >> 8) & 15) === er && ((mv >> 12) & 15) === ec) return true;
    }
    return false;
  }
  function move(sr, sc, er, ec) {
    var legal = legalMoves(sr, sc);
    var ok = false;
    for (var i = 0; i < legal.length; i++) {
      if (legal[i].to[0] === er && legal[i].to[1] === ec) { ok = true; break; }
    }
    if (!ok) return Object.assign({ success: false, error: 'Illegal move' }, state());
    applyMove(sr, sc, er, ec);
    return Object.assign({ success: true, captured: moves[moves.length - 1][4] }, state());
  }
  function aiMove() {
    if (state().game_over) return Object.assign({ success: false, error: 'Game is over' }, state());
    stats = { source: 'none', time: 0, nodes: 0, depth: 0, nps: 0 };
    var m = 0xffff;
    var usedBook = false;
    var ply = moves.length;
    var d = view();
    if (hasBook && ply < BOOK_PLY_MAX) {
      var hist = [];
      for (var i = 0; i < ply; i++) {
        var mv = moves[i];
        var h = (mv[0] | (mv[1] << 4) | (mv[2] << 8) | (mv[3] << 12)) & 0xffff;
        hist.push(h);
        d.setUint16(BOOK_HIST + 2 * i, h, true);
      }
      if (ex.xq_book_position(ply, BOOK_HIST) >= 0) {
        m = ex.xq_book_move(ply, BOOK_HIST, randomU32());
        usedBook = (m !== 0xffff);
      }
    }
    if (usedBook) {
      stats = { source: 'opening_book', time: 0, nodes: 0, depth: 0, nps: 0, score: 0 };
    } else {
      m = ex.xq_ai_move_ex
        ? ex.xq_ai_move_ex(depth, thinkingTime, 1, 50, 2)
        : ex.xq_ai_move(depth, thinkingTime);
      if (m === 0xffff) return Object.assign({ success: false, error: 'No legal moves' }, state());
      ex.xq_stats(SP);
      var SOURCES = ['none', 'search', 'search_timeout', 'pro_book', 'opening_book', 'egtb:unavailable'];
      stats = {
        source: SOURCES[i32at(5)] || 'search',
        time: i32at(2) / 1000,
        nodes: i32at(0),
        depth: i32at(1),
        nps: i32at(3),
        score: i32at(4),
      };
    }
    var sr = m & 15, sc = (m >> 4) & 15, er = (m >> 8) & 15, ec = (m >> 12) & 15;
    applyMove(sr, sc, er, ec);
    return Object.assign({
      success: true,
      move: { from: [sr, sc], to: [er, ec] },
      captured: moves[moves.length - 1][4],
    }, state());
  }
  async function aiMoveWithDelay() {
    var t0 = Date.now();
    var res = aiMove();
    var src = res && res.search_stats && res.search_stats.source;
    if (bookThinkMs > 0 && src === 'opening_book') {
      await new Promise(function (resolve) { setTimeout(resolve, bookThinkMs); });
      if (res.search_stats) res.search_stats.time = (Date.now() - t0) / 1000;
    }
    return res;
  }
  function evalOnly(args) {
    var st = state();
    if (st.game_over) return { success: false, error: 'Game is over' };
    var think = (args && args.think_ms > 0) ? args.think_ms : thinkingTime;
    var m = ex.xq_ai_move_ex
      ? ex.xq_ai_move_ex(depth, think, 1, 50, 2)
      : ex.xq_ai_move(depth, think);
    ex.xq_stats(SP);
    var ev = { time: i32at(2) / 1000, nodes: i32at(0), depth: i32at(1), nps: i32at(3), score: i32at(4) };
    var best = null;
    if (m !== 0xffff) best = [m & 15, (m >> 4) & 15, (m >> 8) & 15, (m >> 12) & 15];
    return { success: true, score: ev.score, bestmove: best, stats: ev };
  }
  function reset() {
    ex.xq_reset();
    moves = [];
    snapshots = [boardRows()];
    stats = { source: 'none', time: 0, nodes: 0, depth: 0, nps: 0 };
    return state();
  }
  function takeback(count) {
    var n = Math.max(0, Math.min(Number(count) || 1, moves.length));
    if (n) {
      ex.xq_takeback(n);
      moves.splice(moves.length - n, n);
      snapshots.splice(snapshots.length - n, n);
    }
    return Object.assign({ success: true }, state());
  }
  function resign(player) {
    ex.xq_resign(player === 'red' ? 1 : 2);
    return Object.assign({ success: true }, state());
  }
  function settings(s) {
    if (s.depth) depth = Number(s.depth);
    if (s.think) thinkingTime = Number(s.think) * 1000;
    if (s.bookThink !== undefined) bookThinkMs = Math.max(0, Number(s.bookThink) || 0) * 1000;
    return { success: true };
  }
  /* 残局关卡：从初始局面重放一段合法着法，到达关卡起点。不改 C 源码。 */
  /* moves 为扁平数组 [sr,sc,er,ec, sr,sc,er,ec, ...]，按 4 个一组重放到关卡起点 */
  function loadMoves(ms) {
    reset();
    for (var i = 0; i + 3 < ms.length; i += 4) {
      var r = move(ms[i], ms[i + 1], ms[i + 2], ms[i + 3]);
      if (!r.success) return Object.assign({ success: false, error: 'bad setup move ' + (i >> 2) }, state());
    }
    return Object.assign({ success: true }, state());
  }

  reset();
  return {
    state: state, legalMoves: legalMoves, move: move, aiMoveWithDelay: aiMoveWithDelay,
    evalOnly: evalOnly, reset: reset, takeback: takeback, resign: resign,
    settings: settings, loadMoves: loadMoves,
  };
}

CTX.onMessage = async function (ev) {
  var msg = ev.data || {};
  var id = msg.id;
  var op = msg.op;
  var args = msg.args || {};
  try {
    if (op === 'init') {
      await boot();
      CTX.postMessage({ id: id, ok: true, ready: true });
      return;
    }
    if (!engine) await boot();
    var data;
    switch (op) {
      case 'state': data = engine.state(); break;
      case 'legal': data = { moves: engine.legalMoves(args.row, args.col) }; break;
      case 'move': data = engine.move(args.sr, args.sc, args.er, args.ec); break;
      case 'ai': data = await engine.aiMoveWithDelay(); break;
      case 'hint': data = engine.evalOnly({ think_ms: args.think_ms }); break;
      case 'undo': data = engine.takeback(args.count || 2); break;
      case 'reset': data = engine.reset(); break;
      case 'load': data = engine.loadMoves(args.moves || []); break;
      case 'resign': data = engine.resign(args.player); break;
      case 'settings':
        curSettings = {
          depth: args.depth !== undefined ? args.depth : curSettings.depth,
          think: args.think !== undefined ? args.think : curSettings.think,
          bookThink: args.bookThink !== undefined ? args.bookThink : curSettings.bookThink,
        };
        data = engine.settings(curSettings);
        break;
      default: throw new Error('unknown op: ' + op);
    }
    CTX.postMessage({ id: id, ok: true, data: data });
  } catch (err) {
    CTX.postMessage({ id: id, ok: false, error: String((err && err.stack) || err) });
  }
};
