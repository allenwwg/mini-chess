/* 生成残局闯关关卡（P1 版）：引擎自我对弈，导出合法着法前缀作为关卡起点。
 * - 多局不同种子对弈，红方正常深度、黑方浅深度，保证局面偏向红方（玩家接手红方能赢）
 * - 按局面去重、过滤（红先、红优、未结束），按红方优势降序排序
 * - 按优势四分位分入 入门/进阶/挑战/大师 四档
 * - 着法用扁平数组 [sr,sc,er,ec, sr,sc,er,ec, ...]，Worker 侧按 4 个一组解析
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
function dv() { return new DataView(ex.memory.buffer); }
function u16(i) { return dv().getUint16(SP + 2 * i, true); }

function make(m) {
  const sr = m & 15, sc = (m >> 4) & 15, er = (m >> 8) & 15, ec = (m >> 12) & 15;
  ex.xq_make(sr, sc, er, ec);
  return [sr, sc, er, ec];
}
function ai(depth, ms) { return ex.xq_ai_move_ex(depth, ms, 1, 50, 2); }

/* 当前局面签名（90 格棋子 + 行棋方），用于去重 */
function boardSig() {
  ex.xq_board(SP);
  const d = dv();
  let s = '';
  for (let i = 0; i < 90; i++) s += String.fromCharCode(d.getUint8(SP + i));
  return s + '|' + ex.xq_side();
}

/* 收集当前行棋方全部合法着法（u16 打包），用于开局随机扰动 */
function allLegal() {
  ex.xq_board(SP);
  const d = dv();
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

/* 固定种子 LCG，保证可复现 */
function lcg(seed) {
  let s = seed >>> 0;
  return function () {
    s = (Math.imul(s, 1664525) + 1013904223) >>> 0;
    return s;
  };
}

const CHECKS = [6, 10, 14, 18, 22];   // 采集检查点（偶数 ply，轮到红方）
const MAX_PLY = 24;
const TARGET = 120;                    // 目标关卡数
const CAND_TARGET = 150;               // 候选缓冲，去重/过滤后取前 TARGET
const MIN_EVAL = 30;                   // 红方静态优势下限（过滤掉近乎均势/劣势的局面）

const NAMES = [
  '小试牛刀', '初露锋芒', '渐入佳境', '过关斩将', '妙手回春', '运筹帷幄',
  '势如破竹', '所向披靡', '棋逢对手', '力挽狂澜', '登峰造极', '独孤求败',
  '兵贵神速', '声东击西', '釜底抽薪', '隔岸观火', '李代桃僵', '抛砖引玉',
  '假道伐虢', '借刀杀人', '以逸待劳', '趁火打劫', '浑水摸鱼', '树上开花',
];
const HINTS = [
  '先出动车马，抢占有利位置。',
  '注意保护将帅，防止对方偷袭。',
  '寻找对方防线的薄弱环节。',
  '子力协调，逐步推进。',
  '利用子力优势，主动进攻。',
  '算清变化，避免无谓兑子。',
  '抓住机会，速战速决。',
  '稳扎稳打，不给对手机会。',
  '局面复杂，冷静思考。',
  '调动全部子力，发起总攻。',
  '优先限制对方主力活动。',
  '攻守兼备，勿贪子失先。',
];
const TIER_NAMES = ['入门', '进阶', '挑战', '大师'];

const candidates = [];
const seen = new Set();
let game = 0;
while (candidates.length < CAND_TARGET && game < 60) {
  ex.xq_reset();
  const seq = [];            // 扁平着法序列
  const rnd = lcg(1000 + game * 7919);
  game++;
  for (let ply = 0; ply <= MAX_PLY; ply++) {
    if (ex.xq_result() !== 0) break;
    // 采集检查点（ply>0 且为偶数，轮到红方）
    if (ply > 0 && ply % 2 === 0 && CHECKS.indexOf(ply) >= 0) {
      const ev = ex.xq_eval();
      const sig = boardSig();
      if (ev >= MIN_EVAL && !seen.has(sig)) {
        seen.add(sig);
        candidates.push({ eval: ev, moves: seq.slice() });
      }
    }
    if (ply === MAX_PLY) break;
    const red = ply % 2 === 0;
    let m;
    if (red) {
      m = ai(6, 180);                       // 红方正常搜索 -> 稳定占优
    } else if (ply === 1) {
      const legal = allLegal();            // 黑方首步随机扰动，制造不同分支
      m = legal.length ? legal[rnd() % legal.length] : ai(2, 60);
    } else {
      m = ai(2, 60);                        // 黑方浅深度 -> 红方优势累积
    }
    if (m === 0xffff) break;
    const [sr, sc, er, ec] = make(m);
    seq.push(sr, sc, er, ec);
  }
}

if (candidates.length === 0) {
  console.error('no candidate levels generated');
  process.exit(1);
}

// 按红方优势降序（优势越大越简单），取前 TARGET，再按四分位分档
candidates.sort((a, b) => b.eval - a.eval);
const picked = candidates.slice(0, Math.min(TARGET, candidates.length));
const perTier = Math.ceil(picked.length / 4);

const levels = picked.map((c, i) => {
  const tier = Math.min(3, Math.floor(i / perTier));
  return {
    id: i + 1,
    name: NAMES[i % NAMES.length],
    tier: tier,
    tierName: TIER_NAMES[tier],
    eval: c.eval,
    desc: '红方先行，将死黑方',
    hint: HINTS[i % HINTS.length],
    moves: c.moves,
  };
});

const outDir = path.join(__dirname, '../js');
fs.mkdirSync(outDir, { recursive: true });
let out = '/* 由 tools/gen_levels.js 生成：引擎自我对弈的合法着法前缀，玩家从该局面执红接手。\n';
out += ' * moves 为扁平数组 [sr,sc,er,ec, ...]；tier 0-3 = 入门/进阶/挑战/大师；eval 为红方静态优势分。 */\n';
out += "'use strict';\n";
out += 'var LEVELS = ' + JSON.stringify(levels) + ';\n';
out += 'module.exports = LEVELS;\n';
fs.writeFileSync(path.join(outDir, 'levels.js'), out);

const tierCount = [0, 0, 0, 0];
levels.forEach((l) => tierCount[l.tier]++);
console.log('candidates=' + candidates.length + ' picked=' + levels.length);
console.log('tiers: ' + tierCount.map((n, i) => TIER_NAMES[i] + '=' + n).join(', '));
console.log('eval range: ' + levels[levels.length - 1].eval + ' .. ' + levels[0].eval);
console.log('wrote js/levels.js, bytes=' + out.length);
