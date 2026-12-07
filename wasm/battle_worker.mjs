import fs from 'node:fs';
import assert from 'node:assert/strict';
import { parentPort, workerData } from 'node:worker_threads';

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

const {
  start, count, movetime, depth, maxPly, seed,
} = workerData;

function makeRnd(s) {
  let x = s;
  return function rnd() {
    x = (x * 1103515245 + 12345) & 0x7fffffff;
    return x / 0x80000000;
  };
}

function allLegal(e) {
  const out = [];
  for (let r = 0; r < 10; r++) for (let c = 0; c < 9; c++) {
    for (const m of e.legalMoves(r, c)) out.push([r, c, m.to[0], m.to[1]]);
  }
  return out;
}

function apply(e, m) {
  const res = e.move(m[0], m[1], m[2], m[3]);
  return res.success;
}

const tally = { v1: 0, r6: 0, draws: 0 };
const totals = {
  v1: { nodes: 0, time: 0, depth: 0, moves: 0 },
  r6: { nodes: 0, time: 0, depth: 0, moves: 0 },
};
const results = [];

for (let i = 0; i < count; i++) {
  const g = start + i;
  const rnd = makeRnd(seed + g * 7919);
  const redIsV1 = g % 2 === 0;
  v1.reset(); r6.reset();
  const settings = depth ? { search_depth: depth, thinking_time: 10 } : { thinking_time: movetime };
  v1.settings(settings); r6.settings(settings);

  let divergent = false;
  for (let p = 0; p < 4 && !divergent; p++) {
    const ms = allLegal(v1);
    const m = ms[Math.floor(rnd() * ms.length)];
    if (!apply(v1, m) || !apply(r6, m)) divergent = true;
  }

  let plies = divergent ? 0 : 4;
  let reason = divergent ? 'opening-divergence' : 'ply-limit';
  while (!divergent && plies < maxPly) {
    const s1 = v1.state();
    if (s1.game_over) { reason = s1.end_reason || 'game-over'; break; }
    const isRed = s1.current_player === 'red';
    const key = isRed === redIsV1 ? 'v1' : 'r6';
    const eng = key === 'v1' ? v1 : r6;
    const other = key === 'v1' ? r6 : v1;
    const res = eng.aiMove();
    if (!res.success) {
      if (res.error === 'Game is over') {
        const v1Over = v1.state().game_over;
        const r6Over = r6.state().game_over;
        if (v1Over !== r6Over) {
          divergent = true;
          const r6Why = r6.state().end_reason;
          const v1Why = v1.state().end_reason;
          reason = 'terminal-divergence:v1=' + v1Why + ',r6=' + r6Why;
          break;
        }
      }
      reason = res.error || 'ai-failed';
      break;
    }
    const mv = [res.move.from[0], res.move.from[1], res.move.to[0], res.move.to[1]];
    if (!apply(other, mv)) {
      divergent = true;
      reason = (key === 'v1' ? 'r6-rejects-v1-move' : 'v1-rejects-r6-move') + ':' + mv.join(',');
      break;
    }
    const st = eng.state().search_stats;
    totals[key].nodes += st.nodes || 0;
    totals[key].time += st.time || 0;
    totals[key].depth += st.depth || 0;
    totals[key].moves++;
    plies++;
    if (v1.state().board.join('|') !== r6.state().board.join('|')) {
      divergent = true;
      reason = 'board-divergence';
      break;
    }
  }

  if (divergent) {
    tally.draws++;
    results.push({ game: g + 1, v1Red: redIsV1, plies, reason, winner: 'divergent', divergent: true });
    continue;
  }
  const w = v1.state().winner;
  if (w === null || w === 'draw') tally.draws++;
  else if ((w === 'red') === redIsV1) tally.v1++;
  else tally.r6++;
  results.push({ game: g + 1, v1Red: redIsV1, plies, reason, winner: w });
}

parentPort.postMessage({ worker: workerData.index, tally, totals, results });
