/* 验证关卡起点：重放着法后，用 xq_eval()（红方视角）检查红方优势与行棋方。
 * xq_eval 不落子、不改变局面，静态评估分正=红优。 */
'use strict';
const fs = require('fs');
const path = require('path');
const LEVELS = require('../js/levels.js');

const raw = fs.readFileSync(path.join(__dirname, '../../wasm/xq_r6core.wasm'));
const inst = new WebAssembly.Instance(new WebAssembly.Module(raw), {
  env: { now_ms: () => Date.now() },
});
const ex = inst.exports;

function boardText() {
  const SP = ex.xq_scratch();
  ex.xq_board(SP);
  const d = new DataView(ex.memory.buffer);
  const lines = [];
  for (let r = 0; r < 10; r++) {
    let s = '';
    for (let c = 0; c < 9; c++) s += String.fromCharCode(d.getUint8(SP + r * 9 + c));
    lines.push(s.replace(/\./g, '·'));
  }
  return lines;
}

console.log('id  name        side  evalRed  gameOver  redP  blackP  status');
let okCount = 0;
for (const lv of LEVELS) {
  ex.xq_reset();
  let bad = false;
  for (const m of lv.moves) {
    if (ex.xq_make(m[0], m[1], m[2], m[3]) === 0xffff) { bad = true; break; }
  }
  const side = ex.xq_side() === 1 ? 'red' : 'black';
  const ev = ex.xq_eval();
  const b = boardText().join('');
  const redP = (b.match(/[KABRHCP]/g) || []).length;
  const blackP = (b.match(/[kabrhcp]/g) || []).length;
  // 闯关合格标准：合法、红方先行、红方静态优势>0、未结束
  const ok = !bad && side === 'red' && ev > 0 && ex.xq_result() === 0;
  if (ok) okCount++;
  console.log(
    String(lv.id).padEnd(3),
    lv.name.padEnd(10),
    side.padEnd(5),
    String(ev).padStart(7),
    String(ex.xq_result() !== 0).padStart(9),
    String(redP).padStart(5),
    String(blackP).padStart(7),
    (ok ? 'OK' : 'REJECT') + (bad ? ' BAD' : '')
  );
}
console.log('qualified: ' + okCount + '/' + LEVELS.length);
