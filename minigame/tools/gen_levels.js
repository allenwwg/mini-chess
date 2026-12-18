/* 生成残局闯关关卡：引擎自我对弈，导出合法着法前缀作为关卡起点。
 * 红方用正常深度、黑方用浅深度，保证局面偏向红方（玩家接手红方能赢）。
 * 输出 js/levels.js（CommonJS，供小游戏 require）。 */
'use strict';
const fs = require('fs');
const path = require('path');

const raw = fs.readFileSync(path.join(__dirname, '../../wasm/xq_r6core.wasm'));
const inst = new WebAssembly.Instance(new WebAssembly.Module(raw), {
  env: { now_ms: () => Date.now() },
});
const ex = inst.exports;
const SP = ex.xq_scratch();
const dv = new DataView(ex.memory.buffer);
function u16(i) { return dv.getUint16(SP + 2 * i, true); }

function make(m) {
  const sr = m & 15, sc = (m >> 4) & 15, er = (m >> 8) & 15, ec = (m >> 12) & 15;
  ex.xq_make(sr, sc, er, ec);
  return [sr, sc, er, ec];
}
function ai(depth, ms) { return ex.xq_ai_move_ex(depth, ms, 1, 50, 2); }

/* 收集当前行棋方的全部合法着法（打包 u16），用于开局随机扰动，
 * 让三组关卡从不同的局面出发，避免确定性自我对弈产生重复关卡。 */
function allLegal() {
  ex.xq_board(SP);
  const d = new DataView(ex.memory.buffer);
  const side = ex.xq_side();
  const out = [];
  for (let r = 0; r < 10; r++) {
    for (let c = 0; c < 9; c++) {
      const p = String.fromCharCode(d.getUint8(SP + r * 9 + c));
      if (p === '.') continue;
      const isRed = p === p.toUpperCase();
      if ((side === 1) !== isRed) continue;
      const n = ex.xq_legal_moves(r, c, SP);
      for (let i = 0; i < n; i++) out.push(u16(i));
    }
  }
  return out;
}

const CHECKS = [8, 12, 16];
const NAMES = [
  '小试牛刀', '初露锋芒', '渐入佳境', '过关斩将',
  '妙手回春', '运筹帷幄', '势如破竹', '所向披靡',
  '棋逢对手', '力挽狂澜', '登峰造极', '独孤求败',
];
const HINTS = [
  '先出动车马，抢占有利位置。',
  '注意保护自己的将帅，防止对方偷袭。',
  '寻找对方防线的薄弱环节。',
  '子力协调，逐步推进。',
  '利用子力优势，主动进攻。',
  '算清变化，避免无谓兑子。',
  '抓住机会，速战速决。',
  '稳扎稳打，不给对手机会。',
  '局面复杂，冷静思考。',
  '劣势中寻反击，先稳住阵脚。',
  '精确计算每一步的价值。',
  '调动全部子力，发起总攻。',
];

/* 固定种子 LCG，保证关卡可复现。 */
function lcg(seed) {
  let s = seed >>> 0;
  return function () {
    s = (Math.imul(s, 1664525) + 1013904223) >>> 0;
    return s;
  };
}

const MAX_PLY = 20;
const levels = [];
for (let g = 0; g < 4; g++) {
  ex.xq_reset();
  const seq = [];
  const rnd = lcg(12345 + g * 7919);
  for (let ply = 0; ply <= MAX_PLY; ply++) {
    if (ex.xq_result() !== 0) break;
    const ci = CHECKS.indexOf(ply);
    if (ci >= 0 && ply > 0) {
      const idx = g * CHECKS.length + ci;
      if (idx < 12) {
        levels.push({
          id: idx + 1,
          name: NAMES[idx],
          desc: '红方先行，将死黑方',
          hint: HINTS[idx],
          moves: seq.slice(),
        });
      }
    }
    if (ply === MAX_PLY) break;
    const red = ply % 2 === 0;
    let m;
    if (red) {
      m = ai(6, 200); // 红方始终正常搜索 -> 稳定占优
    } else if (ply === 1) {
      const legal = allLegal();
      m = legal.length ? legal[rnd() % legal.length] : ai(1, 30); // 黑方首步随机扰动开局分支
    } else {
      m = ai(2, 80); // 黑方深度2：红方占优但对局能延续到检查点
    }
    if (m === 0xffff) break;
    seq.push(make(m));
  }
}

if (levels.length < 12) console.warn('only generated ' + levels.length + ' levels');

const outDir = path.join(__dirname, '../js');
fs.mkdirSync(outDir, { recursive: true });
let out = '/* 由 tools/gen_levels.js 生成：引擎自我对弈的合法着法前缀，玩家从该局面执红接手。 */\n';
out += "'use strict';\n";
out += 'var LEVELS = ' + JSON.stringify(levels, null, 2) + ';\n';
out += 'module.exports = LEVELS;\n';
fs.writeFileSync(path.join(outDir, 'levels.js'), out);
console.log('wrote ' + levels.length + ' levels, bytes=' + out.length);
levels.forEach((l) => console.log(l.id, l.name, 'setup plies=' + l.moves.length));
