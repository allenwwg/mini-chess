import fs from 'node:fs';
import assert from 'node:assert/strict';

const WASM_FILES = {
  'xq.wasm': fs.readFileSync(new URL('./xq.wasm', import.meta.url)),
  'xq_r6core.wasm': fs.readFileSync(new URL('./xq_r6core.wasm', import.meta.url)),
};

globalThis.fetch = async (url) => {
  const name = String(url).split('/').pop();
  const buf = WASM_FILES[name];
  if (!buf) throw new Error('unknown wasm: ' + name);
  return {
    ok: true,
    status: 200,
    arrayBuffer: async () => buf.buffer.slice(buf.byteOffset, buf.byteOffset + buf.byteLength),
  };
};

await import('./xq.js');
const v1 = await globalThis.XQ.create('xq.wasm');
const r6 = await globalThis.XQ.create('xq_r6core.wasm');

const GAMES = Number(process.env.GAMES || 8);
const MOVETIME = Number(process.env.MOVETIME || 0.15);
const DEPTH = Number(process.env.DEPTH || 0);
const MAX_PLY = Number(process.env.MAX_PLY || 120);
let seed = Number(process.env.SEED || 20261206);
function rnd() {
  seed = (seed * 1103515245 + 12345) & 0x7fffffff;
  return seed / 0x80000000;
}

function allLegal(e) {
  const s = e.state();
  const out = [];
  for (let r = 0; r < 10; r++) for (let c = 0; c < 9; c++) {
    for (const m of e.legalMoves(r, c)) out.push([r, c, m.to[0], m.to[1]]);
  }
  return out;
}

function apply(e, m) {
  const res = e.move(m[0], m[1], m[2], m[3]);
  if (!res.success) throw new Error('illegal move on synchronized board: ' + JSON.stringify(m));
}

const tally = { v1: 0, r6: 0, draws: 0 };
const totals = {
  v1: { nodes: 0, time: 0, depth: 0, moves: 0 },
  r6: { nodes: 0, time: 0, depth: 0, moves: 0 },
};
const results = [];

for (let g = 0; g < GAMES; g++) {
  v1.reset(); r6.reset();
  v1.settings(DEPTH ? { search_depth: DEPTH, thinking_time: 10 } : { thinking_time: MOVETIME });
  r6.settings(DEPTH ? { search_depth: DEPTH, thinking_time: 10 } : { thinking_time: MOVETIME });
  const redIsV1 = g % 2 === 0;

  for (let p = 0; p < 4; p++) {
    const ms = allLegal(v1);
    const m = ms[Math.floor(rnd() * ms.length)];
    apply(v1, m); apply(r6, m);
  }

  let plies = 4;
  let reason = 'ply-limit';
  while (plies < MAX_PLY) {
    const s1 = v1.state();
    if (s1.game_over) { reason = s1.end_reason || 'game-over'; break; }
    const isRed = s1.current_player === 'red';
    const key = isRed === redIsV1 ? 'v1' : 'r6';
    const eng = key === 'v1' ? v1 : r6;
    const other = key === 'v1' ? r6 : v1;
    const res = eng.aiMove();
    if (!res.success) { reason = res.error || 'ai-failed'; break; }
    apply(other, [res.move.from[0], res.move.from[1], res.move.to[0], res.move.to[1]]);
    const st = eng.state().search_stats;
    totals[key].nodes += st.nodes || 0;
    totals[key].time += st.time || 0;
    totals[key].depth += st.depth || 0;
    totals[key].moves++;
    plies++;
    const s2 = v1.state();
    assert.equal(s2.board.join('|'), r6.state().board.join('|'), 'board divergence');
  }

  const w = v1.state().winner;
  if (w === null || w === 'draw') { tally.draws++; }
  else if ((w === 'red') === redIsV1) tally.v1++;
  else tally.r6++;
  results.push({ game: g + 1, v1Red: redIsV1, plies, reason, winner: w });
  console.log('game ' + (g + 1) + ' v1=' + (redIsV1 ? 'red' : 'black') +
              ' plies=' + plies + ' winner=' + w + ' reason=' + reason);
}

console.log('--- result ---');
console.log('v1 wins=' + tally.v1 + ' r6core wins=' + tally.r6 + ' draws=' + tally.draws);
for (const k of ['v1', 'r6']) {
  const t = totals[k];
  console.log(k + ' moves=' + t.moves + ' nodes=' + t.nodes +
              ' time=' + t.time.toFixed(2) + 's nps=' + Math.round(t.nodes / (t.time || 1)) +
              ' avgDepth=' + (t.moves ? (t.depth / t.moves).toFixed(1) : '0'));
}
console.log(JSON.stringify(results));
