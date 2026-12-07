/* Replay parity_eval_ref.json on xq_r6core.wasm and assert evaluate diff=0.
 *
 * Prefers the native xq_eval export. If a build lacks it, a temporary shim is
 * compiled from xq_r6core.c with the local Zig toolchain into os.tmpdir();
 * no production file is modified. The shim is skipped when xq_eval exists.
 *
 * Run: node wasm/parity_eval.mjs
 * Outputs: parity_eval.out, parity_eval_result.json
 */
import fs from 'node:fs';
import os from 'node:os';
import crypto from 'node:crypto';
import path from 'node:path';
import { spawnSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const REF_FILE = path.join(HERE, 'parity_eval_ref.json');
const OUT_FILE = path.join(HERE, 'parity_eval.out');
const RESULT_FILE = path.join(HERE, 'parity_eval_result.json');

function wasmFp() {
  const f = path.join(HERE, 'xq_r6core.wasm');
  const b = fs.readFileSync(f);
  return { sha256: crypto.createHash('sha256').update(b).digest('hex'),
    mtime_utc: fs.statSync(f).mtime.toISOString() };
}

function ensureEvalWasm() {
  const native = path.join(HERE, 'xq_r6core.wasm');
  const exp = WebAssembly.Module.exports(new WebAssembly.Module(fs.readFileSync(native)));
  if (exp.some((x) => x.name === 'xq_eval')) {
    return { file: native, evalName: 'xq_eval', shim: false };
  }
  const zig = path.join(HERE, 'tools', 'zig-x86_64-windows-0.14.1', 'zig.exe');
  if (!fs.existsSync(zig)) throw new Error('zig missing; cannot build eval shim: ' + zig);
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'r6core-eval-'));
  const src = path.join(tmp, 'shim.c');
  const dst = path.join(tmp, 'xq_r6core_eval.wasm');
  const inc = HERE.replace(/\\/g, '/') + '/xq_r6core.c';
  fs.writeFileSync(src, [
    '#include "' + inc + '"',
    '__attribute__((export_name("xq_eval_test"))) int xq_eval_test(void){ return evaluate(&G); }',
  ].join('\n'), 'ascii');
  const args = ['cc', '-target', 'wasm32-freestanding', '-O2', '-nostdlib',
    '-Wl,--no-entry', '-Wl,--export-memory', '-Wl,--initial-memory=67108864',
    '-I', HERE, src, '-o', dst];
  const r = spawnSync(zig, args, { encoding: 'utf8' });
  if (r.status !== 0) throw new Error('zig shim build failed: ' + String(r.stderr || '').slice(0, 400));
  return { file: dst, evalName: 'xq_eval_test', shim: true };
}

function run() {
  if (!fs.existsSync(REF_FILE)) throw new Error('missing ' + REF_FILE + ' ; run parity_eval.py first');
  const ref = JSON.parse(fs.readFileSync(REF_FILE, 'utf8'));
  const info = ensureEvalWasm();
  const bytes = fs.readFileSync(info.file);
  const instance = new WebAssembly.Instance(new WebAssembly.Module(bytes), {
    env: { now_ms: () => Number(process.hrtime.bigint() / 1000000n) },
  });
  const e = instance.exports;
  const evalFn = e[info.evalName];
  if (typeof evalFn !== 'function') throw new Error('eval export missing: ' + info.evalName);

  e.xq_reset();
  const initGot = evalFn();
  const initBad = initGot !== ref.init_eval;
  let total = initBad ? 1 : 0;
  let bad = initBad ? 1 : 0;
  let maxAbsDiff = initBad ? Math.abs(initGot - ref.init_eval) : 0;
  const failures = [];
  if (initBad) failures.push({ seq: -1, ply: 0, got: initGot, want: ref.init_eval });

  for (let si = 0; si < ref.seqs.length; si++) {
    const s = ref.seqs[si];
    e.xq_reset();
    for (let i = 0; i < s.moves.length; i++) {
      const m = s.moves[i];
      e.xq_make(m[0], m[1], m[2], m[3]);
      const got = evalFn();
      const want = s.evals[i + 1];
      total++;
      const d = got - want;
      if (d !== 0) {
        bad++;
        if (failures.length < 12) failures.push({ seq: si, ply: i + 1, move: m, got, want, diff: d });
      }
      if (Math.abs(d) > maxAbsDiff) maxAbsDiff = Math.abs(d);
    }
  }
  const pass = bad === 0;
  const result = {
    test: 'evaluate_parity',
    status: pass ? 'PASS' : 'FAIL',
    source: info.shim ? 'xq_r6core.c + zig shim (' + info.evalName + ')' : 'xq_r6core.wasm (' + info.evalName + ')',
    wasm: wasmFp(),
    seed: ref.seed,
    sequences: ref.seqs.length,
    positions: total,
    mismatches: bad,
    max_abs_diff: maxAbsDiff,
    init: { wasm: initGot, native: ref.init_eval },
    failures,
  };
  fs.writeFileSync(RESULT_FILE, JSON.stringify(result, null, 2), 'ascii');
  const lines = [
    'evaluate parity: ' + result.status,
    'source=' + result.source,
    'wasm sha=' + result.wasm.sha256.slice(0, 16) + ' mtime=' + result.wasm.mtime_utc,
    'seed=' + result.seed + ' sequences=' + result.sequences + ' positions=' + total,
    'mismatches=' + bad + ' max_abs_diff=' + maxAbsDiff,
    'init wasm=' + initGot + ' native=' + ref.init_eval,
  ];
  if (failures.length) lines.push('first_failures=' + JSON.stringify(failures.slice(0, 4)));
  lines.push('result=' + RESULT_FILE);
  const txt = lines.join('\n') + '\n';
  fs.writeFileSync(OUT_FILE, txt, 'ascii');
  process.stdout.write(txt);
  process.exitCode = pass ? 0 : 1;
}

try {
  run();
} catch (err) {
  const txt = 'evaluate parity: ERROR\n' + String((err && err.stack) || err) + '\n';
  fs.writeFileSync(OUT_FILE, txt, 'ascii');
  process.stdout.write(txt);
  process.exitCode = 2;
}
