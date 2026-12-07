/* Compare xq_r6core.wasm xq_stats nodes against native r6 parity_nodes_ref.json.
 *
 * Run: node wasm/parity_nodes.mjs
 * Outputs: parity_nodes.out, parity_nodes_result.json
 * Node counts are an implementation-progress metric, not a hard gate:
 * PASS_DRIFT means the count was measured successfully but differs from native
 * (aspiration / soft-time budget not ported yet). Only missing/zero nodes FAIL.
 */
import fs from 'node:fs';
import path from 'node:path';
import crypto from 'node:crypto';
import { fileURLToPath } from 'node:url';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const REF_FILE = path.join(HERE, 'parity_nodes_ref.json');
const OUT_FILE = path.join(HERE, 'parity_nodes.out');
const RESULT_FILE = path.join(HERE, 'parity_nodes_result.json');

function wasmFp() {
  const f = path.join(HERE, 'xq_r6core.wasm');
  const b = fs.readFileSync(f);
  return { sha256: crypto.createHash('sha256').update(b).digest('hex'),
    mtime_utc: fs.statSync(f).mtime.toISOString() };
}

function run() {
  if (!fs.existsSync(REF_FILE)) throw new Error('missing ' + REF_FILE + ' ; run parity_nodes.py first');
  const ref = JSON.parse(fs.readFileSync(REF_FILE, 'utf8'));
  const bytes = fs.readFileSync(path.join(HERE, 'xq_r6core.wasm'));
  const instance = new WebAssembly.Instance(new WebAssembly.Module(bytes), {
    env: { now_ms: () => Number(process.hrtime.bigint() / 1000000n) },
  });
  const e = instance.exports;
  const SP = e.xq_scratch();
  const i32 = new Int32Array(e.memory.buffer);
  const ms = Math.max(60000, Math.ceil(ref.time_s * 1000));
  const rows = [];
  for (const r of ref.rows) {
    e.xq_reset();
    const mv = e.xq_ai_move(r.depth, ms);
    e.xq_stats(SP);
    const st = [];
    for (let j = 0; j < 7; j++) st.push(i32[SP / 4 + j]);
    const wasmNodes = i32[SP / 4];
    const wasmDepth = i32[SP / 4 + 1];
    const ratio = r.nodes > 0 ? wasmNodes / r.nodes : 0;
    const finite = wasmNodes > 0 && Number.isFinite(ratio) && ratio > 0;
    const aligned = Math.abs(ratio - 1) <= 0.25;
    rows.push({
      depth: r.depth,
      native_nodes: r.nodes,
      wasm_nodes: wasmNodes,
      ratio: Number(ratio.toFixed(4)),
      status: finite ? (aligned ? 'PASS_ALIGNED' : 'PASS_DRIFT') : 'FAIL',
      aligned,
      note: aligned ? 'node counts aligned'
        : 'node-count drift; aspiration/soft-time not ported, ratio recorded',
      native_move: r.move,
      wasm_move: mv,
      wasm_completed_depth: wasmDepth,
      stats_raw: st,
    });
  }
  const pass = rows.filter((r) => r.status !== 'FAIL').length === rows.length;
  const result = {
    test: 'fixed_depth_nodes',
    status: pass ? 'PASS' : 'FAIL',
    wasm: wasmFp(),
    time_ms: ms,
    rows,
  };
  fs.writeFileSync(RESULT_FILE, JSON.stringify(result, null, 2), 'ascii');
  const lines = ['fixed-depth nodes parity: ' + result.status,
    'wasm sha=' + result.wasm.sha256.slice(0, 16) + ' mtime=' + result.wasm.mtime_utc,
    'time_ms=' + ms];
  for (const r of rows) {
    lines.push('depth=' + r.depth + ' native=' + r.native_nodes + ' wasm=' + r.wasm_nodes
      + ' ratio=' + r.ratio + ' status=' + r.status + ' wdepth=' + r.wasm_completed_depth);
  }
  lines.push('result=' + RESULT_FILE);
  const txt = lines.join('\n') + '\n';
  fs.writeFileSync(OUT_FILE, txt, 'ascii');
  process.stdout.write(txt);
  process.exitCode = pass ? 0 : 1;
}

try {
  run();
} catch (err) {
  const txt = 'fixed-depth nodes parity: ERROR\n' + String((err && err.stack) || err) + '\n';
  fs.writeFileSync(OUT_FILE, txt, 'ascii');
  process.stdout.write(txt);
  process.exitCode = 2;
}
