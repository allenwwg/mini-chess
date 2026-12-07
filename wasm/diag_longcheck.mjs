/* Replay diag_longcheck_ref.json on xq_r6core.wasm and compare long-check
 * state / result / end_reason / lc-filter behaviour.
 *
 * The shipped wasm has no board-setup or raw-legal export, so a temporary Zig
 * shim is compiled from xq_r6core.c into os.tmpdir() (no production edits).
 *
 * Run: node wasm/diag_longcheck.mjs
 * Outputs: diag_longcheck.out, diag_longcheck_result.json
 */
import fs from 'node:fs';
import os from 'node:os';
import crypto from 'node:crypto';
import path from 'node:path';
import { spawnSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const REF_FILE = path.join(HERE, 'diag_longcheck_ref.json');
const OUT_FILE = path.join(HERE, 'diag_longcheck.out');
const RESULT_FILE = path.join(HERE, 'diag_longcheck_result.json');

function wasmFp() {
  const f = path.join(HERE, 'xq_r6core.wasm');
  const b = fs.readFileSync(f);
  return { sha256: crypto.createHash('sha256').update(b).digest('hex'),
    mtime_utc: fs.statSync(f).mtime.toISOString() };
}

function buildShim() {
  const zig = path.join(HERE, 'tools', 'zig-x86_64-windows-0.14.1', 'zig.exe');
  if (!fs.existsSync(zig)) throw new Error('zig missing: ' + zig);
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'r6core-lc-'));
  const src = path.join(tmp, 'shim.c');
  const dst = path.join(tmp, 'xq_r6core_lc.wasm');
  const inc = HERE.replace(/\\/g, '/') + '/xq_r6core.c';
  fs.writeFileSync(src, [
    '#include "' + inc + '"',
    '__attribute__((export_name("xq_setup_board_test"))) void xq_setup_board_test(const i8 *b, int side) {',
    '  int i; xq_reset(); for (i = 0; i < 90; i++) G.b[i] = b[i];',
    '  G.side = (i8)side; G.hlen = 0; G.halfmove = 0; G.resigned = 0;',
    '  find_kings(&G); zrecalc(&G); recalc_mat_pst(&G); clear_tt(&G);',
    '}',
    '__attribute__((export_name("xq_set_lc_test"))) void xq_set_lc_test(int n, const i8 *sides, const i8 *gave) {',
    '  int i; for (i = 0; i < n && i < MAX_HIST; i++) { G.ch_side[i] = (u8)sides[i]; G.ch_gave[i] = (u8)gave[i]; }',
    '}',
    '__attribute__((export_name("xq_legal_raw_test"))) int xq_legal_raw_test(int sr, int sc, u16 *out) {',
    '  (void)sr; (void)sc; return gen_legal(&G, out, 0);',
    '}',
  ].join('\n'), 'ascii');
  const args = ['cc', '-target', 'wasm32-freestanding', '-O2', '-nostdlib',
    '-Wl,--no-entry', '-Wl,--export-memory', '-Wl,--initial-memory=67108864',
    '-I', HERE, src, '-o', dst];
  const r = spawnSync(zig, args, { encoding: 'utf8' });
  if (r.status !== 0) throw new Error('zig shim build failed: ' + String(r.stderr || '').slice(0, 400));
  return dst;
}

const PIECE = { '.': 0, K: 1, A: 2, B: 3, R: 4, H: 5, C: 6, P: 7,
  k: -1, a: -2, b: -3, r: -4, h: -5, c: -6, p: -7 };

function unpack(m) { return [m & 15, (m >> 4) & 15, (m >> 8) & 15, (m >> 12) & 15]; }
function key(m) { return m.join(','); }

function run() {
  if (!fs.existsSync(REF_FILE)) throw new Error('missing ' + REF_FILE + ' ; run diag_longcheck.py first');
  const ref = JSON.parse(fs.readFileSync(REF_FILE, 'utf8'));
  const bytes = fs.readFileSync(buildShim());
  const instance = new WebAssembly.Instance(new WebAssembly.Module(bytes), {
    env: { now_ms: () => Number(process.hrtime.bigint() / 1000000n) },
  });
  const e = instance.exports;
  const SP = e.xq_scratch();
  const i8 = new Int8Array(e.memory.buffer);
  const u16 = new Uint16Array(e.memory.buffer);
  const rows = [];

  for (const c of ref.cases) {
    for (let i = 0; i < 90; i++) {
      const row = ref.board[Math.floor(i / 9)];
      i8[SP + i] = PIECE[row[i % 9]] === undefined ? 0 : PIECE[row[i % 9]];
    }
    e.xq_setup_board_test(SP, 1);
    for (let cy = 0; cy < c.cycles; cy++) {
      for (const m of ref.cycle) e.xq_make(m[0], m[1], m[2], m[3]);
    }
    if (c.mutual) {
      const n = c.check_history_len;
      for (let i = 0; i < n; i++) {
        i8[SP + 200 + i] = i % 2 === 0 ? 1 : 2;
        i8[SP + 400 + i] = 1;
      }
      e.xq_set_lc_test(n, SP + 200, SP + 400);
    }
    const stateCode = e.xq_longcheck_state();
    const winnerCode = e.xq_result();
    const endReason = e.xq_end_reason();
    const rawN = e.xq_legal_raw_test(0, 3, SP + 800);
    const raw = [];
    for (let i = 0; i < rawN; i++) raw.push(unpack(u16[(SP + 800) / 2 + i]));
    const RAW = new Set(raw.map(key));
    const filtered = [];
    for (const [r, col] of [[0, 0], [0, 3]]) {
      const n = e.xq_legal_moves(r, col, SP + 1200);
      for (let i = 0; i < n; i++) filtered.push(unpack(u16[(SP + 1200) / 2 + i]));
    }
    const FILT = new Set(filtered.map(key));
    const removed = raw.map(key).filter((k) => !FILT.has(k)).sort();
    const nativeRemoved = c.removed.map(key).sort();
    const checks = {
      state: stateCode === c.state_code,
      winner: winnerCode === c.winner_code,
      full_count: raw.length === c.full_count,
      filtered_count: filtered.length === c.filtered_count,
      removed: JSON.stringify(removed) === JSON.stringify(nativeRemoved),
    };
    const pass = Object.values(checks).every(Boolean);
    rows.push({
      name: c.name,
      status: pass ? 'PASS' : 'FAIL',
      native: {
        state_code: c.state_code, winner_code: c.winner_code,
        full: c.full_count, filtered: c.filtered_count, removed: nativeRemoved,
      },
      wasm: {
        state_code: stateCode, winner_code: winnerCode, end_reason: endReason,
        full: raw.length, filtered: filtered.length, removed,
      },
      checks,
    });
  }
  const pass = rows.every((r) => r.status === 'PASS');
  const result = { test: 'longcheck_parity', status: pass ? 'PASS' : 'FAIL', wasm: wasmFp(), rows };
  fs.writeFileSync(RESULT_FILE, JSON.stringify(result, null, 2), 'ascii');
  const lines = ['long-check parity: ' + result.status,
    'wasm sha=' + result.wasm.sha256.slice(0, 16) + ' mtime=' + result.wasm.mtime_utc];
  for (const r of rows) {
    lines.push('case=' + r.name + ' ' + r.status
      + ' state n=' + r.native.state_code + '/w=' + r.wasm.state_code
      + ' winner n=' + r.native.winner_code + '/w=' + r.wasm.winner_code
      + ' reason=' + r.wasm.end_reason
      + ' full n=' + r.native.full + '/w=' + r.wasm.full
      + ' filt n=' + r.native.filtered + '/w=' + r.wasm.filtered
      + ' removed n=' + JSON.stringify(r.native.removed) + '/w=' + JSON.stringify(r.wasm.removed));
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
  const txt = 'long-check parity: ERROR\n' + String((err && err.stack) || err) + '\n';
  fs.writeFileSync(OUT_FILE, txt, 'ascii');
  process.stdout.write(txt);
  process.exitCode = 2;
}
