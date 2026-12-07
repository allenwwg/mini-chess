import fs from 'node:fs';
import assert from 'node:assert/strict';

const bytes = fs.readFileSync(new URL('./xq.wasm', import.meta.url));
const { instance } = await WebAssembly.instantiate(bytes, {
  env: { now_ms: () => Number(process.hrtime.bigint() / 1000000n) },
});
const e = instance.exports;
const SP = e.xq_scratch();
const u16 = new Uint16Array(e.memory.buffer);
e.xq_reset();

const ours = [];
for (let r = 0; r < 10; r++) for (let c = 0; c < 9; c++) {
  const n = e.xq_legal_moves(r, c, SP);
  for (let i = 0; i < n; i++) {
    const m = u16[SP / 2 + i];
    ours.push([m & 15, (m >> 4) & 15, (m >> 8) & 15, (m >> 12) & 15]);
  }
}

const ref = JSON.parse(fs.readFileSync(new URL('./ref_divide.json', import.meta.url), 'utf8'));
const key = (m) => m.join(',');
const refSet = new Set(ref.d1.map(key));
const ourSet = new Set(ours.map(key));
const extra = ours.filter((m) => !refSet.has(key(m)));
const missing = ref.d1.filter((m) => !ourSet.has(key(m)));
console.log('d1: ours=' + ours.length + ' ref=' + ref.d1.length +
            ' extra=' + JSON.stringify(extra) + ' missing=' + JSON.stringify(missing));
assert.equal(extra.length, 0);
assert.equal(missing.length, 0);

const d2 = [];
for (const m of ref.d2) {
  const [sr, sc, er, ec] = m[0];
  e.xq_reset();
  e.xq_make(sr, sc, er, ec);
  let n = 0;
  for (let r = 0; r < 10; r++) for (let c = 0; c < 9; c++) n += e.xq_legal_moves(r, c, SP);
  d2.push([key(m[0]), n, m[1]]);
}
const bad = d2.filter((x) => x[1] !== x[2]);
console.log('d2: ' + (d2.length - bad.length) + '/' + d2.length + ' divide entries match');
if (bad.length) console.log('mismatches=' + JSON.stringify(bad.slice(0, 10)));
assert.equal(bad.length, 0);
