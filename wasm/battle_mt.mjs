import { Worker } from 'node:worker_threads';
import os from 'node:os';

const GAMES = Number(process.env.GAMES || 40);
const MOVETIME = Number(process.env.MOVETIME || 0.15);
const DEPTH = Number(process.env.DEPTH || 0);
const MAX_PLY = Number(process.env.MAX_PLY || 120);
const SEED = Number(process.env.SEED || 20261207);
const WORKERS = Math.max(1, Math.min(Number(process.env.WORKERS || 4), GAMES));

const t0 = Date.now();
const chunks = [];
for (let i = 0; i < WORKERS; i++) {
  const start = Math.floor(i * GAMES / WORKERS);
  const end = Math.floor((i + 1) * GAMES / WORKERS);
  if (end > start) chunks.push({ start, count: end - start });
}

const tally = { v1: 0, r6: 0, draws: 0 };
const totals = {
  v1: { nodes: 0, time: 0, depth: 0, moves: 0 },
  r6: { nodes: 0, time: 0, depth: 0, moves: 0 },
};
const results = [];

await Promise.all(chunks.map((chunk, index) => new Promise((resolve, reject) => {
  const worker = new Worker(new URL('./battle_worker.mjs', import.meta.url), {
    workerData: {
      index, start: chunk.start, count: chunk.count,
      movetime: MOVETIME, depth: DEPTH, maxPly: MAX_PLY, seed: SEED,
    },
  });
  worker.on('message', (msg) => {
    for (const k of ['v1', 'r6']) tally[k] += msg.tally[k];
    tally.draws += msg.tally.draws;
    for (const k of ['v1', 'r6']) {
      for (const f of ['nodes', 'time', 'depth', 'moves']) totals[k][f] += msg.totals[k][f];
    }
    results.push(...msg.results);
    worker.terminate();
    resolve();
  });
  worker.on('error', reject);
  worker.on('exit', (code) => { if (code !== 0) reject(new Error('worker exit ' + code)); });
})));

results.sort((a, b) => a.game - b.game);
const divergent = results.filter((r) => r.divergent);
console.log('=== ' + GAMES + ' games, ' + WORKERS + ' workers, ' +
            (DEPTH ? 'depth=' + DEPTH : 'movetime=' + MOVETIME + 's') +
            ' === divergent=' + divergent.length + ' ===');
for (const r of results) {
  console.log('game ' + String(r.game).padStart(2) + ' v1=' + (r.v1Red ? 'red ' : 'black') +
              ' plies=' + String(r.plies).padStart(3) +
              ' winner=' + String(r.winner).padEnd(5) + ' reason=' + r.reason);
}
console.log('--- result ---');
console.log('v1 wins=' + tally.v1 + '  r6core wins=' + tally.r6 + '  draws=' + tally.draws);
const decisive = tally.v1 + tally.r6;
console.log('decisive score: v1 ' + (decisive ? (100 * tally.v1 / decisive).toFixed(1) : '0.0') + '%' +
            ' / r6core ' + (decisive ? (100 * tally.r6 / decisive).toFixed(1) : '0.0') + '%');
for (const k of ['v1', 'r6']) {
  const s = totals[k];
  console.log(k + ' moves=' + s.moves + ' nodes=' + s.nodes +
              ' time=' + s.time.toFixed(1) + 's nps=' + Math.round(s.nodes / (s.time || 1)) +
              ' avgDepth=' + (s.moves ? (s.depth / s.moves).toFixed(2) : '0'));
}
console.log('wall=' + ((Date.now() - t0) / 1000).toFixed(1) + 's cpus=' + os.cpus().length);
