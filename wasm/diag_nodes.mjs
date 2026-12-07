import fs from 'node:fs';

const files = {
  'xq.wasm': fs.readFileSync(new URL('./xq.wasm', import.meta.url)),
  'xq_r6core.wasm': fs.readFileSync(new URL('./xq_r6core.wasm', import.meta.url)),
};
globalThis.fetch = async (url) => {
  const name = String(url).split('/').pop();
  const buf = files[name];
  if (!buf) throw new Error('unknown wasm ' + name);
  return { ok: true, status: 200, arrayBuffer: async () => buf.buffer.slice(buf.byteOffset, buf.byteOffset + buf.byteLength) };
};
await import('./xq.js');

for (const name of ['xq.wasm', 'xq_r6core.wasm']) {
  const e = await globalThis.XQ.create(name);
  for (const d of [1, 2, 3, 4, 5]) {
    e.reset();
    e.settings({ search_depth: d, thinking_time: 120 });
    const t0 = Date.now();
    const mv = e.aiMove();
    const dt = (Date.now() - t0) / 1000;
    const st = e.state().search_stats;
    console.log(name + ' depth=' + d + ' nodes=' + st.nodes + ' sec=' + dt.toFixed(3) +
                ' move=' + JSON.stringify(mv.move) + ' stats=' + JSON.stringify(st));
  }
}
