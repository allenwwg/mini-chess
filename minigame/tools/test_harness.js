/* Node 模拟抖音小游戏环境，端到端验证 Worker 协议与引擎适配。
 * 用标准 WebAssembly + brotli 解压模拟 TTWebAssembly，用内存通道模拟 worker.onMessage。
 * 用法：node tools/test_harness.js */
'use strict';
const fs = require('fs');
const path = require('path');
const zlib = require('zlib');

// ---- 模拟 TTWebAssembly ----
const wasmPath = path.join(__dirname, '../wasm/xq_r6core.wasm.br');
const wasmBytes = zlib.brotliDecompressSync(fs.readFileSync(wasmPath));
global.TTWebAssembly = {
  async instantiate(p, importObj) {
    if (String(p).indexOf('xq_r6core.wasm.br') < 0) throw new Error('bad wasm path: ' + p);
    const result = await WebAssembly.instantiate(wasmBytes, importObj);
    return { module: result.module, instance: result.instance };
  },
};

// ---- 模拟 worker 全局对象 ----
let workerOnMessage = null;
global.worker = {
  postMessage(msg) { pending.push(msg); },
};
const pending = [];
global.performance = { now: () => Date.now() };

// 加载 worker 脚本（它把回调赋给 worker.onMessage）
require('../workers/chess.js');

let nextId = 1;
function call(op, args) {
  return new Promise((resolve, reject) => {
    const id = nextId++;
    const before = pending.length;
    global.worker.onMessage({ data: { id: id, op: op, args: args || {} } });
    // 找到本次新增的响应
    const tick = () => {
      const msg = pending.find((m) => m.id === id);
      if (!msg) { if (pending.length > before) return reject(new Error('no response for ' + op)); return setTimeout(tick, 1); }
      msg.ok ? resolve(msg.data) : reject(new Error(msg.error));
    };
    tick();
  });
}

(async function () {
  try {
    // 注意：worker 脚本里 onMessage 是 async，需等它就绪（init 触发 boot）
    // 直接发 init，回调内部 await boot 后 postMessage
    await call('init');
    console.log('PASS init: engine booted');

    let st = await call('state');
    console.log('PASS state: player=' + st.current_player + ' pieces=' + st.board.flat().filter((c) => c !== '.').length);

    const legal = await call('legal', { row: 2, col: 1 }); // 红炮（引擎 row0=红方）
    if (!legal.moves.length) throw new Error('红炮无合法着法');
    console.log('PASS legal: 红炮 ' + legal.moves.length + ' 种走法');

    st = await call('move', { sr: 2, sc: 1, er: 2, ec: 4 }); // 炮二平五
    if (!st.success) throw new Error('move failed');
    console.log('PASS move: 炮二平五, move_count=' + st.move_count);

    st = await call('ai');
    if (!st.success) throw new Error('ai failed');
    console.log('PASS ai: 黑方应手 ' + JSON.stringify(st.move) + ', stats=' + JSON.stringify(st.search_stats));

    const hint = await call('hint', { think_ms: 300 });
    if (!hint.success || !hint.bestmove) throw new Error('hint failed');
    console.log('PASS hint: bestmove=' + JSON.stringify(hint.bestmove));

    st = await call('undo', { count: 2 });
    if (st.move_count !== 0) throw new Error('undo failed: ' + st.move_count);
    console.log('PASS undo: back to move_count=0');

    const LEVELS = require('../js/levels.js');
    st = await call('load', { moves: LEVELS[0].moves });
    if (!st.success) throw new Error('load level failed: ' + st.error);
    if (st.current_player !== 'red') throw new Error('level should start with red');
    console.log('PASS load level ' + LEVELS[0].name + ': player=' + st.current_player + ' move_count=' + st.move_count);

    console.log('\nALL HARNESS TESTS PASSED');
  } catch (e) {
    console.error('FAIL:', e.stack || e);
    process.exit(1);
  }
})();
