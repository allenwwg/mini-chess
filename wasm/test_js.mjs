import fs from 'node:fs';
import assert from 'node:assert/strict';

globalThis.fetch = async (url) => {
  const p = new URL(String(url), new URL('./xq.wasm', import.meta.url));
  const buf = fs.readFileSync(p);
  return { ok: true, status: 200, arrayBuffer: async () => buf.buffer.slice(buf.byteOffset, buf.byteOffset + buf.byteLength) };
};

await import('./xq.js');
const e = await globalThis.XQ.create('xq.wasm');

let s = e.state();
assert.equal(s.board.length, 10);
assert.equal(s.board[0].join(''), 'RHBAKABHR');
assert.equal(s.current_player, 'red');
assert.equal(s.game_over, false);
assert.equal(e.legalMoves(0, 0).length, 2);
assert.equal(e.legalMoves(9, 0).length, 0);

const mv = e.move(0, 0, 1, 0);
assert.equal(mv.success, true);
assert.equal(mv.current_player, 'black');
assert.equal(e.history().move_count, 1);

const ai = e.aiMove();
assert.equal(ai.success, true);
assert.equal(ai.current_player, 'red');
assert.ok(ai.move.from && ai.move.to);

const h = e.history();
assert.equal(h.move_count, 2);
assert.equal(h.snapshots.length, 3);
assert.equal(h.snapshots[0].current_player, 'red');

const tb = e.takeback(2);
assert.equal(tb.move_count, 0);
assert.equal(tb.current_player, 'red');
assert.equal(tb.board[0].join(''), 'RHBAKABHR');

const r = e.reset();
assert.equal(r.move_count, 0);
assert.equal(e.history().snapshots.length, 1);

console.log('ALL PASS (JS wrapper)');
