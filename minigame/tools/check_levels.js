/* 验证关卡：重放扁平着法 [sr,sc,er,ec,...] 后，用 xq_eval()（红方视角）检查
 * 红方优势、行棋方、是否已结束、着法是否全部合法。xq_eval 不落子、不改局面。 */
'use strict';
const fs = require('fs');
const path = require('path');
const LEVELS = require('../js/levels.js');

const raw = fs.readFileSync(path.join(__dirname, '../../wasm/xq_r6core.wasm'));
const inst = new WebAssembly.Instance(new WebAssembly.Module(raw), {
  env: { now_ms: () => Date.now() },
});
const ex = inst.exports;

const TIER_NAMES = ['入门', '进阶', '挑战', '大师'];
const tierCount = [0, 0, 0, 0];
let okCount = 0;
const problems = [];

for (const lv of LEVELS) {
  ex.xq_reset();
  let bad = false;
  const mv = lv.moves;
  for (let i = 0; i + 3 < mv.length; i += 4) {
    if (ex.xq_make(mv[i], mv[i + 1], mv[i + 2], mv[i + 3]) === 0xffff) { bad = true; break; }
  }
  const side = ex.xq_side() === 1 ? 'red' : 'black';
  const ev = ex.xq_eval();
  const over = ex.xq_result() !== 0;
  // 合格：着法全合法、红先、红优、未结束
  const ok = !bad && side === 'red' && ev > 0 && !over;
  if (ok) okCount++; else problems.push(lv.id + ' ' + lv.name + (bad ? ' [BAD-MOVE]' : '') + (side !== 'red' ? ' [NOT-RED]' : '') + (over ? ' [OVER]' : '') + (ev <= 0 ? ' [EVAL<=0]' : ''));
  tierCount[lv.tier]++;
}

console.log('total=' + LEVELS.length + ' qualified=' + okCount);
console.log('tiers: ' + tierCount.map((n, i) => TIER_NAMES[i] + '=' + n).join(', '));
if (problems.length) {
  console.log('PROBLEMS (' + problems.length + '):');
  problems.slice(0, 20).forEach((p) => console.log('  ' + p));
} else {
  console.log('all levels valid');
}
