import fs from 'node:fs';
import assert from 'node:assert/strict';

const bytes = fs.readFileSync(new URL('./xq.wasm', import.meta.url));
const { instance } = await WebAssembly.instantiate(bytes, {
  env: { now_ms: () => Number(process.hrtime.bigint() / 1000000n) },
});
const e = instance.exports;
const SP = e.xq_scratch();
const u8 = new Uint8Array(e.memory.buffer);
const i32 = new Int32Array(e.memory.buffer);
const u16 = new Uint16Array(e.memory.buffer);

const board = () => {
  e.xq_board(SP);
  const rows = [];
  for (let r = 0; r < 10; r++) rows.push(String.fromCharCode(...u8.subarray(SP + r * 9, SP + r * 9 + 9)));
  return rows;
};
const unpack = (m) => [m & 15, (m >> 4) & 15, (m >> 8) & 15, (m >> 12) & 15];

let fails = 0;
function check(name, fn) {
  try { fn(); console.log('PASS ' + name); }
  catch (err) { fails++; console.log('FAIL ' + name + ': ' + err.message); }
}

check('exports', () => {
  for (const k of ['xq_reset', 'xq_board', 'xq_legal_moves', 'xq_make', 'xq_undo',
                   'xq_ai_move', 'xq_perft', 'xq_stats', 'xq_result', 'xq_end_reason'])
    assert.equal(typeof e[k], 'function', k);
  assert.ok(e.memory instanceof WebAssembly.Memory);
});

check('initial board', () => {
  e.xq_reset();
  const b = board();
  assert.equal(b[0], 'RHBAKABHR');
  assert.equal(b[9], 'rhbakabhr');
  assert.equal(b[2][1], 'C');
  assert.equal(b[3][0], 'P');
  assert.equal(b[6][0], 'p');
  assert.equal(e.xq_side(), 1);
});

check('perft INIT d1-d4', () => {
  e.xq_reset();
  const expected = [44, 1920, 79666, 3290240];
  for (let d = 1; d <= 4; d++) {
    const t = Date.now();
    const got = e.xq_perft(d);
    console.log('  perft d' + d + ' = ' + got + '  (' + (Date.now() - t) + 'ms)');
    assert.equal(got, expected[d - 1], 'depth ' + d);
  }
});

check('rook legal moves from (0,0)', () => {
  e.xq_reset();
  const n = e.xq_legal_moves(0, 0, SP);
  const dst = [];
  for (let i = 0; i < n; i++) {
    const m = u16[SP / 2 + i];
    assert.deepEqual(unpack(m).slice(0, 2), [0, 0]);
    dst.push(unpack(m).slice(2).join(','));
  }
  assert.deepEqual(dst.sort(), ['1,0', '2,0']);
});

check('make / undo roundtrip', () => {
  e.xq_reset();
  const before = board().join('|');
  const cap = e.xq_make(0, 0, 1, 0);
  assert.equal(cap, 0);
  assert.equal(e.xq_side(), -1);
  assert.equal(board()[0][0], '.');
  assert.equal(board()[1][0], 'R');
  e.xq_undo(0, 0, 1, 0, cap);
  assert.equal(e.xq_side(), 1);
  assert.equal(board().join('|'), before);
});

check('ai move returns a legal move', () => {
  e.xq_reset();
  const m = e.xq_ai_move(4, 2000);
  assert.notEqual(m, 0xffff);
  const [sr, sc, er, ec] = unpack(m);
  const n = e.xq_legal_moves(sr, sc, SP);
  let found = false;
  for (let i = 0; i < n; i++) if (u16[SP / 2 + i] === m) found = true;
  assert.ok(found, 'AI move not in legal list');
  e.xq_stats(SP);
  console.log('  stats nodes=' + i32[SP / 4] + ' depth=' + i32[SP / 4 + 1] +
              ' ms=' + i32[SP / 4 + 2] + ' nps=' + i32[SP / 4 + 3]);
  assert.ok(i32[SP / 4] > 0);
});

check('result / end reason on initial position', () => {
  e.xq_reset();
  assert.equal(e.xq_result(), 0);
  assert.equal(e.xq_end_reason(), 0);
  assert.equal(e.xq_in_check(1), 0);
  assert.equal(e.xq_in_check(-1), 0);
  assert.equal(e.xq_move_count(), 0);
});

console.log(fails ? ('FAILED ' + fails) : 'ALL PASS');
process.exit(fails ? 1 : 0);
