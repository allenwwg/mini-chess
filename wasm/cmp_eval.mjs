import fs from 'node:fs';

const ref = JSON.parse(fs.readFileSync(new URL('./cmp_eval.json', import.meta.url), 'utf8'));
const buf = fs.readFileSync(new URL('./xq_r6core.wasm', import.meta.url));
const { instance } = await WebAssembly.instantiate(buf, {
  env: { now_ms: () => Number(process.hrtime.bigint() / 1000000n) },
});
const e = instance.exports;
e.xq_reset();
console.log('init  wasm=' + e.xq_eval() + ' r6=' + ref.init);
for (const [m, want] of ref.seq) {
  e.xq_make(m[0], m[1], m[2], m[3]);
  const got = e.xq_eval();
  console.log('  ' + m.join(',') + ' wasm=' + got + ' r6=' + want + ' diff=' + (got - want));
}
