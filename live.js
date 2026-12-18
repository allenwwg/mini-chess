/* ============================================================
 * live.js — 象棋直播输出页（live.html 配套）
 * 设计基准 1920×1080（竖屏 1080×1920），JS 整体缩放适配窗口。
 *
 * 模式（?mode=）：
 *   play   人机对弈（默认），本页落子 + 推送房间
 *   auto   引擎自动对弈，可直接作为 OBS 浏览器源
 *   follow 跟随房间（纯渲染，轮询 /live/pull），OBS 输出专用
 * 数据约定：search_stats.score 与评估分统一为「红方为正」的绝对分
 * （xq_r6core st_score 原生如此；Pikafish UCI 分为走子方视角，已在
 * worker 内换算；mini_chess 服务端 best_value 同为红方正）。
 * ============================================================ */
'use strict';

// ---------- 0. 参数与配置 ----------
const PARAMS = window.__LIVE_PARAMS || new URLSearchParams(location.search);
// 上次选择持久化：URL 显式参数 > 手动保存的选择 > 默认值
const LIVE_SETTINGS_KEY = 'chess_live_settings_v1';
const SAVED = (function () {
  try { return JSON.parse(localStorage.getItem(LIVE_SETTINGS_KEY) || '{}') || {}; }
  catch (e) { return {}; }
})();
const hasSaved = (k) => Object.prototype.hasOwnProperty.call(SAVED, k);
function savedNum(k, def) {
  const v = SAVED[k];
  if (typeof v === 'number' && isFinite(v)) return v;
  if (typeof v === 'string' && v !== '' && isFinite(parseFloat(v))) return parseFloat(v);
  return def;
}
function savedStr(k, def) {
  const v = SAVED[k];
  return (typeof v === 'string' && v !== '') ? v : def;
}
function savedBool(k, def) {
  return typeof SAVED[k] === 'boolean' ? SAVED[k] : def;
}
// cfg key → URL 参数名（URL 显式指定的字段不写入记忆，避免 OBS follow URL 污染默认页）
const URL_KEYS = {
  mode: 'mode', room: 'room', platform: 'platform', layout: 'layout', theme: 'theme',
  title: 'title', sub: 'sub', nameRed: 'red', nameBlack: 'black', humanSide: 'side',
  engine: 'engine', thinkSec: 'think', masterMode: 'master', bookPool: 'pool',
  depth: 'depth', clockMin: 'clock', stepSec: 'step',
  secondMin: 'second', arrow: 'arrow', evalOn: 'eval', sound: 'sound', voice: 'voice',
  toast: 'toast', flip: 'flip', autoNew: 'auto_new', autoDelay: 'delay',
  minStepMs: 'minstep', minStepBlackMs: 'minstep_black',
  evalMs: 'eval_ms', commentary: 'commentary', cstyle: 'cstyle', voteSeconds: 'votesec',
  ttsEngine: 'tts', ttsVoice: 'voice_name',
  promoSec: 'promo', safeTop: 'safe_top', safeBottom: 'safe_bottom',
};
const urlPinned = new Set(Object.keys(URL_KEYS).filter(k => PARAMS.get(URL_KEYS[k]) !== null));
function saveSettings() {
  try {
    const out = {};
    Object.keys(URL_KEYS).forEach(k => {
      if (!urlPinned.has(k)) out[k] = cfg[k];
    });
    localStorage.setItem(LIVE_SETTINGS_KEY, JSON.stringify(out));
  } catch (e) { /* localStorage 不可用（隐私模式/file://）时静默 */ }
}
function pnum(name, def) {
  const v = parseFloat(PARAMS.get(name));
  return isFinite(v) ? v : def;
}
function pstr(name, def) {
  const v = PARAMS.get(name);
  return (v === null || v === '') ? def : v;
}
function pbool(name, def) {
  const v = PARAMS.get(name);
  if (v === null) return def;
  return v !== '0' && v !== 'false';
}

const cfg = {
  mode: pstr('mode', savedStr('mode', 'play')),
  room: pstr('room', savedStr('room', 'default')),
  platform: pstr('platform', hasSaved('platform') ? savedStr('platform', 'generic')
    : (PARAMS.get('douyin') === '1' ? 'douyin' : 'generic')),
  layout: pstr('layout', savedStr('layout', '')),
  theme: pstr('theme', savedStr('theme', 'ttxq')),
  title: pstr('title', savedStr('title', '象棋巅峰对局')),
  sub: pstr('sub', savedStr('sub', '第 1 局 · 实时对弈')),
  nameRed: pstr('red', savedStr('nameRed', '红方')),
  nameBlack: pstr('black', savedStr('nameBlack', '黑方')),
  humanSide: pstr('side', savedStr('humanSide', 'red')),
  engine: pstr('engine', savedStr('engine', '')),
  thinkSec: pnum('think', savedNum('thinkSec', 3)),
  // 谱库走法来源：off=引擎搜索 / random=随机选局 / cycle=顺序轮播
  masterMode: pstr('master', savedStr('masterMode', 'off')),
  // 谱池：master=大师对局 / classic=古谱全局
  bookPool: pstr('pool', savedStr('bookPool', 'master')),
  depth: pnum('depth', savedNum('depth', 12)),
  // 天天象棋默认：局时 10 分钟 + 步时 60 秒 + 读秒 1 分钟；URL clock=0 可关局时
  clockMin: pnum('clock', savedNum('clockMin', 10)),
  stepSec: pnum('step', savedNum('stepSec', 60)),
  secondMin: pnum('second', savedNum('secondMin', 1)),
  arrow: pbool('arrow', savedBool('arrow', true)),
  evalOn: pbool('eval', savedBool('evalOn', true)),
  sound: pbool('sound', savedBool('sound', true)),
  voice: pbool('voice', savedBool('voice', true)),
  ttsEngine: pstr('tts', savedStr('ttsEngine', 'edge')),           // edge | system
  ttsVoice: pstr('voice_name', savedStr('ttsVoice', 'xiaoxiao')),  // xiaoxiao | yunxi | xiaoyi | yunyang
  toast: pbool('toast', savedBool('toast', false)),
  flip: pbool('flip', savedBool('flip', false)),
  autoNew: pbool('auto_new', savedBool('autoNew', true)),
  autoDelay: pnum('delay', savedNum('autoDelay', 1200)),
  minStepMs: pnum('minstep', savedNum('minStepMs', 3000)),
  minStepBlackMs: pnum('minstep_black', savedNum('minStepBlackMs', 6000)),
  evalMs: pnum('eval_ms', savedNum('evalMs', 700)),
  commentary: pstr('commentary', hasSaved('commentary')
    ? (SAVED.commentary ? 'on' : 'off') : 'on') !== 'off',
  cstyle: pstr('cstyle', savedStr('cstyle', 'passion')),
  voteSeconds: pnum('votesec', savedNum('voteSeconds', 10)),
  // 周期性互动提醒：0=关闭；默认每 60 秒语音提示点赞/关注/小星星
  promoSec: pnum('promo', savedNum('promoSec', 60)),
};
// 抖音平台默认：竖屏 + 语音报谱 + 走子字幕；若用户上次已选过则尊重记忆，URL 显式仍优先
if (cfg.platform === 'douyin') {
  if (!hasSaved('layout') && PARAMS.get('layout') === null) cfg.layout = 'portrait';
  if (!hasSaved('voice') && PARAMS.get('voice') === null) cfg.voice = true;
  if (!hasSaved('toast') && PARAMS.get('toast') === null) cfg.toast = true;
}
if (!cfg.layout) cfg.layout = 'landscape';
// 抖音安全区（1080×1920 竖屏）：顶部主播信息条 ~170px、底部弹幕/互动栏 ~470px；
// 横屏游戏直播底部遮挡小得多。0 视为「未保存过」（通用模式默认），避免切回抖音时安全区丢失。
cfg.safeTop = pnum('safe_top', savedNum('safeTop', cfg.platform === 'douyin' ? 170 : 0));
const savedSafeBottom = (typeof SAVED.safeBottom === 'number' && SAVED.safeBottom > 0)
  ? SAVED.safeBottom : null;
cfg.safeBottom = pnum('safe_bottom', savedSafeBottom !== null
  ? savedSafeBottom
  : (cfg.platform === 'douyin' ? (cfg.layout === 'portrait' ? 320 : 110) : 0));

// ---------- 1. 视口缩放（定版设计，整体 scale） ----------
const stageEl = document.getElementById('stage');
const S = { scale: 1, w: 1920, h: 1080 };

function fitStage() {
  const portrait = cfg.layout === 'portrait';
  S.w = portrait ? 1080 : 1920;
  S.h = portrait ? 1920 : 1080;
  stageEl.classList.toggle('portrait', portrait);
  stageEl.classList.toggle('landscape', !portrait);
  const vw = window.innerWidth, vh = window.innerHeight;
  S.scale = Math.min(vw / S.w, vh / S.h);
  const left = (vw - S.w * S.scale) / 2;
  const top = (vh - S.h * S.scale) / 2;
  stageEl.style.transform = `translate(${left}px,${top}px) scale(${S.scale})`;
  const fx = document.getElementById('fx-canvas');
  fx.width = S.w; fx.height = S.h;
  requestAnimationFrame(fitConsole);
}

// 控制台展开后不得盖住走棋记录：高度上限 = 记录面板底部到视口底部的距离
function fitConsole() {
  const mp = document.getElementById('moves-panel');
  if (!mp) return;
  const room = Math.floor(window.innerHeight - mp.getBoundingClientRect().bottom - 10);
  if (room >= 200) {
    document.documentElement.style.setProperty('--console-max', room + 'px');
  } else {
    // 竖屏/极小窗口里记录面板贴底，剩余空间不够展开控件：回退默认高度
    document.documentElement.style.removeProperty('--console-max');
  }
}

// 抖音平台：安全区变量 + 样式类（布局/大字/精简面板都挂在 body.platform-douyin 上）
function applyPlatform() {
  const dy = cfg.platform === 'douyin';
  document.body.classList.toggle('platform-douyin', dy);
  const st = dy ? Math.max(0, cfg.safeTop) : 0;
  const sb = dy ? Math.max(0, cfg.safeBottom) : 0;
  document.documentElement.style.setProperty('--safe-top', st + 'px');
  document.documentElement.style.setProperty('--safe-bottom', sb + 'px');
}
window.addEventListener('resize', fitStage);

// ---------- 2. 中文记谱（移植 cn_notation.py 的 move_to_cn） ----------
const PIECE_CN = {
  K: '帅', A: '仕', B: '相', R: '车', H: '马', C: '炮', P: '兵',
  k: '将', a: '士', b: '象', r: '车', h: '马', c: '炮', p: '卒',
};
const PIECE_SHOW = {
  K: '帅', A: '仕', B: '相', R: '车', H: '马', C: '炮', P: '兵',
  k: '将', a: '士', b: '象', r: '車', h: '馬', c: '砲', p: '卒',
  '.': '',
};
const CN_NUM = '一二三四五六七八九';
const STEP_PIECES = new Set(['R', 'C', 'P', 'K']);   // 进/退后跟步数

function fileNo(side, col) { return side === 'red' ? 9 - col : col + 1; }
function numStr(side, n) { return side === 'red' ? CN_NUM[n - 1] : String(n); }

function moveToCn(board, mv) {
  const [sr, sc, er, ec] = mv;
  const p = board[sr] && board[sr][sc];
  if (!p || p === '.') return '？';
  const side = (p === p.toUpperCase()) ? 'red' : 'black';
  // 同路同兵种（区分前后炮/双车）
  const same = [];
  for (let r = 0; r < 10; r++) if (board[r][sc] === p) same.push(r);
  let prefix = '', filepart = numStr(side, fileNo(side, sc));
  if (same.length >= 2) {
    same.sort((a, b) => a - b);
    const idx = same.indexOf(sr);
    const labels = (same.length === 3
      ? (side === 'red' ? ['后', '中', '前'] : ['前', '中', '后'])
      : (side === 'red' ? ['后', '前'] : ['前', '后']));
    prefix = labels[idx] || '';
    filepart = '';
  }
  if (er === sr) {
    return prefix + PIECE_CN[p] + filepart + '平' + numStr(side, fileNo(side, ec));
  }
  const forward = (side === 'red') ? (er > sr) : (er < sr);
  const action = forward ? '进' : '退';
  const target = STEP_PIECES.has(p.toUpperCase())
    ? numStr(side, Math.abs(er - sr))
    : numStr(side, fileNo(side, ec));
  return prefix + PIECE_CN[p] + filepart + action + target;
}

// ---------- 3. 局面回放（记谱 + 复盘快照） ----------
const INITIAL_BOARD = [
  'RHBAKABHR', '.........', '.C.....C.', 'P.P.P.P.P', '.........',
  '.........', 'p.p.p.p.p', '.c.....c.', '.........', 'rhbakabhr',
].map(r => r.split(''));

function cloneBoard(b) { return b.map(r => r.slice()); }

let boardsByPly = [cloneBoard(INITIAL_BOARD)];   // boardsByPly[k] = k 手后的局面
let notations = [];                              // 第 k 手的中文记谱
function rebuildDerived(moveHistory) {
  const b0 = cloneBoard(INITIAL_BOARD);
  boardsByPly = [cloneBoard(b0)];
  notations = [];
  const b = cloneBoard(b0);
  for (const mv of (moveHistory || [])) {
    const [sr, sc, er, ec] = mv;
    notations.push(moveToCn(b, mv));
    const p = b[sr][sc];
    b[sr][sc] = '.';
    b[er][ec] = p;
    boardsByPly.push(cloneBoard(b));
  }
}

// ---------- 4. 音效（Web Audio 合成，与 index.html 同思路） ----------
const SoundFX = {
  ctx: null, noiseBuf: null, master: null, enabled: cfg.sound,
  ac() {
    if (!this.ctx) {
      const AC = window.AudioContext || window.webkitAudioContext;
      if (!AC) return null;
      this.ctx = new AC();
      this.master = this.ctx.createGain();
      this.master.gain.value = 1;
      this.master.connect(this.ctx.destination);
      const n = Math.floor(this.ctx.sampleRate * 0.4);
      this.noiseBuf = this.ctx.createBuffer(1, n, this.ctx.sampleRate);
      const d = this.noiseBuf.getChannelData(0);
      for (let i = 0; i < n; i++) d[i] = Math.random() * 2 - 1;
    }
    if (this.ctx.state === 'suspended') this.ctx.resume();
    return this.ctx;
  },
  noiseHit(t, center, q, decay, gain) {
    const c = this.ac(); if (!c) return;
    const src = c.createBufferSource(); src.buffer = this.noiseBuf;
    const bp = c.createBiquadFilter();
    bp.type = 'bandpass'; bp.frequency.value = center; bp.Q.value = q;
    const g = c.createGain();
    g.gain.setValueAtTime(0.0001, t);
    g.gain.exponentialRampToValueAtTime(gain, t + 0.003);
    g.gain.exponentialRampToValueAtTime(0.0001, t + decay);
    src.connect(bp); bp.connect(g); g.connect(this.master || c.destination);
    src.start(t); src.stop(t + decay + 0.02);
  },
  tone(t, freq, decay, gain) {
    const c = this.ac(); if (!c) return;
    const o = c.createOscillator(); o.type = 'triangle'; o.frequency.value = freq;
    const g = c.createGain();
    g.gain.setValueAtTime(0.0001, t);
    g.gain.exponentialRampToValueAtTime(gain, t + 0.006);
    g.gain.exponentialRampToValueAtTime(0.0001, t + decay);
    o.connect(g); g.connect(this.master || c.destination);
    o.start(t); o.stop(t + decay + 0.02);
  },
  duck(on) {
    const c = this.ac(); if (!c || !this.master) return;
    const target = on ? 0.10 : 1;
    try { this.master.gain.setTargetAtTime(target, c.currentTime, 0.04); } catch (e) {}
  },
  play(kind) {
    if (!this.enabled) return;
    const c = this.ac(); if (!c) return;
    const t = c.currentTime;
    if (kind === 'move') { this.noiseHit(t, 950, 2.2, 0.07, 0.45); this.tone(t, 210, 0.09, 0.22); }
    else if (kind === 'capture') { this.noiseHit(t, 480, 1.1, 0.17, 0.85); this.tone(t, 130, 0.2, 0.5); }
    else if (kind === 'check') {
      this.noiseHit(t, 480, 1.1, 0.17, 0.85);
      this.tone(t + 0.10, 620, 0.26, 0.32); this.tone(t + 0.22, 830, 0.3, 0.32);
    } else if (kind === 'win') {
      [523, 659, 784, 1047, 1319].forEach((f, i) => this.tone(t + i * 0.13, f, 0.38, 0.32));
    }
  },
};
// 浏览器自动播放策略：任何用户交互后恢复 AudioContext（OBS 源无交互时可能静音，
// 属浏览器限制）；同时重试被 not-allowed 拒掉的 TTS 待播文本。
let ttsGestureUnlocked = false;
['pointerdown', 'keydown'].forEach(ev =>
  window.addEventListener(ev, () => {
    SoundFX.ac();
    ttsGestureUnlocked = true;
    if (VoiceFX.pending) {
      const t = VoiceFX.pending;
      VoiceFX.pending = null;
      VoiceFX.lastText = ''; VoiceFX.lastAt = 0;   // 强制重试被拒文本，绕过节流
      VoiceFX.speak(t, 'mate');
    }
  }, { passive: true }));

// ---------- 4b. 语音报谱（朗读中文记谱/解说词，抖音观众听棋） ----------
// 实测（本机 Chromium）：有用户手势后起播 27ms、4 字约 1.5s；无手势时
// speak() 被 autoplay 策略拒绝（error:not-allowed），记到 pending 待
// 下一次手势自动重试。连续 cancel+speak 实测无丢句（快棋 250ms/句 5/5 起播）。
// 优先级：数字越大越优先。高优先级打断低优先级；同级/低级排队或丢弃。
const VOICE_PRIORITY = { PROMO: 10, MOVE: 20, SOCIAL: 30, SYSTEM: 35, COMMENTARY: 50, MATE: 60 };
function voiceLevel(p) {
  if (typeof p === 'number') return p;
  if (p === 'promo') return VOICE_PRIORITY.PROMO;
  if (p === 'move') return VOICE_PRIORITY.MOVE;
  if (p === 'mate') return VOICE_PRIORITY.MATE;
  if (p === 'system') return VOICE_PRIORITY.SYSTEM;
  if (p === true || p === 'commentary') return VOICE_PRIORITY.COMMENTARY;
  return VOICE_PRIORITY.SOCIAL;
}

const VoiceFX = {
  enabled: cfg.voice,
  pending: null,
  voice: null,
  rate: 1.25,
  audio: null, audioURL: null,
  lastText: '', lastAt: 0, lastSource: '',
  queue: [], speaking: false, speakingLevel: 0, currentText: '',
  generation: 0, watchdog: null, nextTimer: null,
  pickVoice() {
    if (this.voice || !window.speechSynthesis) return;
    const vs = window.speechSynthesis.getVoices() || [];
    for (let i = 0; i < vs.length; i++) {
      const lang = (vs[i].lang || '').toLowerCase();
      if (lang.indexOf('zh') === 0) { this.voice = vs[i]; break; }
    }
  },
  isSpeaking() { return this.speaking || !!(this.audio && !this.audio.paused); },
  speak(text, priority) {
    if (!this.enabled || !text || text === '……') return;
    const level = voiceLevel(priority);
    const now = Date.now();
    if (text === this.lastText && now - this.lastAt < 2500) return;
    if (text.length <= 8 && level < VOICE_PRIORITY.COMMENTARY && now - this.lastAt < 1200) return;
    this.lastText = text;
    this.lastAt = now;
    const item = { text, level };
    if (this.speaking) {
      const canInterrupt = level > this.speakingLevel + 10 || level >= VOICE_PRIORITY.MATE;
      if (canInterrupt) {
        this.queue.unshift(item);
        this._stopPlaybackOnly();
        this._next();
      } else if (level >= VOICE_PRIORITY.SOCIAL && this.queue.length < 4
                 && !this.queue.some(q => q.text === text)) {
        this.queue.push(item);
      }
      return;
    }
    this._start(item);
  },
  _start(item) {
    if (!item || !this.enabled) return;
    this._stopPlaybackOnly();
    this.speaking = true;
    this.speakingLevel = item.level;
    this.currentText = item.text;
    this.generation++;
    const gen = this.generation;
    SoundFX.duck(true);
    if (cfg.ttsEngine === 'system') this._speakSystem(item.text, gen);
    else this._speakEdge(item.text, gen);
  },
  _finish(gen) {
    if (gen !== this.generation || !this.speaking) return;
    if (this.watchdog) { clearTimeout(this.watchdog); this.watchdog = null; }
    this.speaking = false;
    this.speakingLevel = 0;
    this.currentText = '';
    SoundFX.duck(false);
    this._next();
  },
  _next() {
    if (this.nextTimer) { clearTimeout(this.nextTimer); this.nextTimer = null; }
    if (!this.queue.length) return;
    this.nextTimer = setTimeout(() => {
      this.nextTimer = null;
      const item = this.queue.shift();
      if (item) this._start(item);
    }, 350);
  },
  _speakSystem(text, gen) {
    if (!window.speechSynthesis) { this._finish(gen); return; }
    this.lastSource = 'system';
    this.pickVoice();
    try {
      window.speechSynthesis.cancel();
      const u = new SpeechSynthesisUtterance(text);
      u.lang = 'zh-CN';
      if (this.voice) u.voice = this.voice;
      u.rate = this.rate;
      u.onend = () => this._finish(gen);
      u.onerror = (e) => {
        if (e && e.error === 'not-allowed') this.pending = text;
        this._finish(gen);
      };
      this.pending = null;
      window.speechSynthesis.speak(u);
      this.watchdog = setTimeout(() => this._finish(gen),
        Math.min(15000, 1800 + text.length * 280));
    } catch (e) { this._finish(gen); }
  },
  async _speakEdge(text, gen) {
    try {
      const r = await fetch(LIVE_BASE + '/tts', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ text, voice: cfg.ttsVoice, rate: 0 }),
      });
      if (gen !== this.generation) return;
      if (!r.ok) { this.lastSource = 'fallback'; this._speakSystem(text, gen); return; }
      const blob = await r.blob();
      if (gen !== this.generation) return;
      if (!blob.size) { this.lastSource = 'fallback'; this._speakSystem(text, gen); return; }
      const url = URL.createObjectURL(blob);
      const audio = new Audio(url);
      audio.volume = 1;
      audio.onended = () => {
        try { URL.revokeObjectURL(url); } catch (e) {}
        if (this.audio === audio) this.audio = null;
        this._finish(gen);
      };
      audio.onerror = () => {
        try { URL.revokeObjectURL(url); } catch (e) {}
        if (this.audio === audio) this.audio = null;
        this.lastSource = 'fallback';
        this._speakSystem(text, gen);
      };
      this.audio = audio;
      this.audioURL = url;
      this.pending = null;
      this.lastSource = 'edge';
      await audio.play();
    } catch (e) {
      if (gen !== this.generation) return;
      if (e && e.name === 'NotAllowedError') { this.pending = text; this.lastSource = 'blocked'; this._finish(gen); }
      else { this.lastSource = 'fallback'; this._speakSystem(text, gen); }
    }
  },
  _stopPlaybackOnly() {
    this.generation++;
    if (this.audio) { try { this.audio.pause(); } catch (e) {} this.audio = null; }
    if (this.audioURL) { try { URL.revokeObjectURL(this.audioURL); } catch (e) {} this.audioURL = null; }
    if (this.watchdog) { clearTimeout(this.watchdog); this.watchdog = null; }
    if (window.speechSynthesis) window.speechSynthesis.cancel();
    this.speaking = false;
    this.speakingLevel = 0;
    this.currentText = '';
    SoundFX.duck(false);
  },
  stopAll() {
    if (this.nextTimer) { clearTimeout(this.nextTimer); this.nextTimer = null; }
    this.queue.length = 0;
    this._stopPlaybackOnly();
  },
};
// 音色列表异步加载：就绪后重新选一次
if (window.speechSynthesis) {
  window.speechSynthesis.onvoiceschanged = () => {
    VoiceFX.voice = null;
    VoiceFX.pickVoice();
  };
  VoiceFX.pickVoice();
}

// ---------- 4c. 走子大字幕（抖音风） ----------
let toastTimer = null;
function showToast(text) {
  if (!cfg.toast || !text) return;
  const el = document.getElementById('move-toast');
  if (!el) return;
  el.textContent = text;
  el.classList.remove('show');
  void el.offsetWidth;
  el.classList.add('show');
  // 字幕与解说互斥：字幕期间解说条淡出，1.6s 后恢复
  document.body.classList.add('toasting');
  if (toastTimer) clearTimeout(toastTimer);
  toastTimer = setTimeout(() => document.body.classList.remove('toasting'), 1600);
}

// 新观众/手动触发：显示可用互动能力（自动进房提示 12 秒内只播一次，防刷屏）
let lastHelpAt = 0, helpTimer = null;
function showHelpToast(viewer, force) {
  const el = document.getElementById('help-toast');
  if (!el) return;
  const now = Date.now();
  if (!force && now - lastHelpAt < 12000) return;
  lastHelpAt = now;
  const who = String(viewer || '新观众').replace(/[&<>"]/g, c =>
    ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
  el.innerHTML = '<b>' + who + ' 进入直播间</b><br>' +
    '发「拱三兵/上左马」投票 · 「加红方/加黑方」分组<br>' +
    '「求和/悔棋/认输」自动裁决 · 点赞/小星星可上屏';
  el.classList.add('show');
  if (helpTimer) clearTimeout(helpTimer);
  helpTimer = setTimeout(() => el.classList.remove('show'), 8000);
  renderCommentary('欢迎 ' + (viewer || '新观众') +
  '！发评论可投票、分组、求和、悔棋、认输', 'social');
}

// 周期性「帮主播做数据」提醒：语音+字幕，文案轮换，不打断正在播的 TTS
const PROMO_TEXTS = [
  '觉得精彩帮忙点个赞，关注主播不迷路，小星星也可以刷起来！',
  '喜欢这盘棋的朋友，点赞关注走一波，点亮小星星支持一下！',
  '想看更多象棋妙局，点关注、点赞，顺手刷几颗小星星！',
];
let lastPromoAt = 0, promoIndex = 0, promoTimer = null;
function startPromoTicker() {
  if (promoTimer) clearInterval(promoTimer);
  lastPromoAt = Date.now();
  promoTimer = setInterval(() => {
    if (!cfg.promoSec || cfg.mode === 'follow' || !cfg.voice) return;
    if (cfg.ttsEngine === 'system' && !window.speechSynthesis) return;
    if (VoiceFX.isSpeaking()) return;   // 周期提醒绝不打断解说/报谱
    if (Date.now() - lastPromoAt < cfg.promoSec * 1000) return;
    lastPromoAt = Date.now();
    const text = PROMO_TEXTS[promoIndex++ % PROMO_TEXTS.length];
    renderCommentary(text, 'promo');   // 字幕 + 低优先级 TTS
  }, 1000);
}
function sendPromoNow() {
  lastPromoAt = Date.now();
  const text = PROMO_TEXTS[promoIndex++ % PROMO_TEXTS.length];
  renderCommentary(text, 'promo');
}

// TTS 自检：Edge 服务状态 + 浏览器手势 + 最近播放来源
async function refreshTtsStatus() {
  const el = document.getElementById('tts-status');
  if (!el) return;
  let srv = null;
  try {
    srv = await fetch(LIVE_BASE + '/tts/status?_=' + Date.now()).then(r => r.json());
  } catch (e) { /* 静默 */ }
  const edgeOK = !!(srv && srv.ok && (srv.fail || 0) < (srv.ok || 1));
  const cache = srv ? (srv.cache_files || 0) : '?';
  const err = srv && srv.last_error ? String(srv.last_error).slice(0, 48) : '';
  const source = VoiceFX.lastSource || '-';
  const gesture = ttsGestureUnlocked ? '已解锁' : '未解锁（点一下页面）';
  const lines = [
    '引擎 ' + (cfg.ttsEngine === 'edge' ? 'Edge 神经音色' : '系统音色') +
      ' · 音色 ' + cfg.ttsVoice + ' · 手势 ' + gesture,
    'Edge 状态 ' + (srv ? (edgeOK ? '可用' : '异常') : '未连接') +
      ' · 成功 ' + (srv ? (srv.ok || 0) : '?') + ' 失败 ' + (srv ? (srv.fail || 0) : '?') +
      ' · 缓存 ' + cache + ' · 最近来源 ' + source,
    (err ? '错误 ' + err : ('最近文本 ' + (srv && srv.last_text ? srv.last_text.slice(0, 28) : '-'))),
  ];
  el.textContent = 'TTS 状态：' + lines.join(' | ');
  el.className = 'tts-status ' + (
    (!cfg.voice) ? 'warn'
      : (!ttsGestureUnlocked) ? 'warn'
      : (cfg.ttsEngine === 'edge' && (!srv || !edgeOK)) ? 'bad'
      : (source === 'fallback' || source === 'blocked') ? 'warn'
      : 'ok');
}
if (window.setInterval) {
  refreshTtsStatus();
  setInterval(refreshTtsStatus, 2000);
}

// ---------- 4d. 开局名称识别（前几手规则表，实时细化） ----------
const CN_NUMS = '一二三四五六七八九';
function normCn(s) {
  return String(s).replace(/[一二三四五六七八九]/g, c => String(CN_NUMS.indexOf(c) + 1));
}
function detectOpening(nts) {
  const m = (nts || []).map(normCn);
  if (!m.length) return '';
  const r0 = m[0], b0 = m[1] || '', r1 = m[2] || '', b1 = m[3] || '';
  if (/^炮[28]平5$/.test(r0)) {
    if (/^炮[28]平5$/.test(b0)) {
      const mirror = (r0 === '炮2平5' && b0 === '炮8平5') || (r0 === '炮8平5' && b0 === '炮2平5');
      return mirror ? '顺炮局' : '列炮局';
    }
    if (/^马[28]进3$/.test(b0) || /^马8进7$/.test(b0)) {
      if (/^象[37]进5$/.test(b1)) return '中炮对飞象';
      if (/^炮8平6$/.test(b1) || /^炮2平4$/.test(b1)) return '中炮对反宫马';
      if (/^马[28]进3$/.test(b1) || /^马8进7$/.test(b1)) return '中炮对屏风马';
      return '中炮对进马';
    }
    if (/^象[37]进5$/.test(b0)) return '中炮对飞象';
    if (/^卒[37]进1$/.test(b0)) return '中炮对进卒';
    return '中炮局';
  }
  if (/^[兵卒][37]进1$/.test(r0)) {
    if (/^炮2平3$/.test(b0)) return '仙人指路对卒底炮';
    if (/^卒[37]进1$/.test(b0)) return '对兵局';
    if (/^炮[28]平5$/.test(b0)) return '仙人指路对中炮';
    return '仙人指路';
  }
  if (/^相[37]进5$/.test(r0)) {
    if (/^炮[28]平5$/.test(b0)) return '飞相局对中炮';
    if (/^马[28]进3$/.test(b0) || /^马8进7$/.test(b0)) return '飞相局对起马';
    return '飞相局';
  }
  if (/^马[28]进3$/.test(r0)) {
    if (/^卒[37]进1$/.test(b0)) return '起马局对进卒';
    return '起马局';
  }
  if (/^炮[28]平6$/.test(r0)) return '过宫炮';
  if (/^炮[28]平4$/.test(r0)) return '仕角炮';
  if (/^炮[28]进2$/.test(r0)) return '巡河炮';
  if (/^炮[28]进3$/.test(r0)) return '过河炮';
  if (/^仕[46]进5$/.test(r0)) return '补仕局';
  if (r1 && /^炮[28]平5$/.test(r1)) return '中炮局';
  return '';
}
function updateOpening() {
  const el = document.getElementById('opening-tag');
  if (!el) return;
  const name = detectOpening(notations);
  el.textContent = name ? '开局 · ' + name : '';
}

// ---------- 5. 棋盘渲染 ----------
const boardGridEl = document.getElementById('board-grid');
const cellsBuilt = { done: false };

function cellTopRow() { return cfg.flip ? 0 : 9; }        // DOM 首行对应的引擎 row
function findCell(row, col) {
  return boardGridEl.querySelector(`.cell[data-row="${row}"][data-col="${col}"]`);
}
function buildBoardCells() {
  boardGridEl.innerHTML = '';
  const r0 = cfg.flip ? 0 : 9, r1 = cfg.flip ? 9 : 0, step = cfg.flip ? 1 : -1;
  for (let row = r0; row !== r1 + step; row += step) {
    for (let col = 0; col < 9; col++) {
      const cell = document.createElement('div');
      cell.className = 'cell';
      cell.dataset.row = row;
      cell.dataset.col = col;
      cell.addEventListener('click', (e) => { e.stopPropagation(); onCellClick(row, col); });
      boardGridEl.appendChild(cell);
    }
  }
  cellsBuilt.done = true;
  renderBoardCoords();   // 翻转棋盘后重新标路号
}

function initBoardSvg() {
  const svg = document.getElementById('board-svg');
  let s = '';
  for (let i = 0; i < 10; i++) {
    const y = i * 50 + 25;
    s += `<line x1="25" y1="${y}" x2="425" y2="${y}" stroke="var(--line)" stroke-width="1.6"/>`;
  }
  for (let j = 0; j < 9; j++) {
    const x = j * 50 + 25;
    s += `<line x1="${x}" y1="25" x2="${x}" y2="225" stroke="var(--line)" stroke-width="1.6"/>`;
    s += `<line x1="${x}" y1="275" x2="${x}" y2="475" stroke="var(--line)" stroke-width="1.6"/>`;
  }
  // 九宫斜线（每格 50 单位，一角连对角）
  s += `<line x1="175" y1="25" x2="275" y2="125" stroke="var(--line)" stroke-width="1.6"/>`;
  s += `<line x1="275" y1="25" x2="175" y2="125" stroke="var(--line)" stroke-width="1.6"/>`;
  s += `<line x1="175" y1="375" x2="275" y2="475" stroke="var(--line)" stroke-width="1.6"/>`;
  s += `<line x1="275" y1="375" x2="175" y2="475" stroke="var(--line)" stroke-width="1.6"/>`;
  s += `<text class="river-text" x="100" y="260" font-size="28" font-weight="bold" fill="var(--line-strong)" opacity="0.5" font-family="KaiTi,STKaiti,serif">楚河</text>`;
  s += `<text class="river-text" x="286" y="260" font-size="28" font-weight="bold" fill="var(--line-strong)" opacity="0.5" font-family="KaiTi,STKaiti,serif">漢界</text>`;
  // 坐标单独成组：翻转棋盘时要按当前上下方重新绘制
  s += `<g id="board-coords"></g>`;
  svg.innerHTML = s;
  renderBoardCoords();
}

// 棋盘路号：黑方用阿拉伯 1~9、红方用汉字 一~九，均从各自右侧起数。
// 红方在下方时，屏幕从左到右应是 九八七六五四三二一（不是 一二三四…）。
function renderBoardCoords() {
  const g = document.getElementById('board-coords');
  if (!g) return;
  const redAtTop = !!cfg.flip;
  let s = '';
  for (let col = 0; col < 9; col++) {
    const x = col * 50 + 25;
    const redFile = 9 - col;     // 引擎列 -> 红方路号
    const blackFile = col + 1;   // 引擎列 -> 黑方路号
    const top = redAtTop ? CN_NUMS[redFile - 1] : String(blackFile);
    const bottom = redAtTop ? String(blackFile) : CN_NUMS[redFile - 1];
    s += `<text class="board-coord ${redAtTop ? 'coord-cn' : 'coord-num'}" x="${x}" y="18" text-anchor="middle">${top}</text>`;
    s += `<text class="board-coord ${redAtTop ? 'coord-num' : 'coord-cn'}" x="${x}" y="495" text-anchor="middle">${bottom}</text>`;
  }
  // 行号只是辅助定位，不属于中文记谱，淡化显示
  for (let row = 0; row < 10; row++) {
    const y = (9 - row) * 50 + 25;
    s += `<text class="board-coord coord-row" x="10" y="${y + 4}" text-anchor="middle">${row}</text>`;
  }
  g.innerHTML = s;
}

function viewBoard() {
  if (reviewPly !== null) return boardsByPly[reviewPly] || INITIAL_BOARD;
  return (state && state.board) || INITIAL_BOARD;
}
function viewLastMove() {
  if (reviewPly !== null) {
    const mh = (state && state.move_history) || [];
    return reviewPly > 0 ? mh[reviewPly - 1] : null;
  }
  return state ? state.last_move : null;
}

function renderBoard() {
  const B = viewBoard();
  for (let row = 9; row >= 0; row--) {
    for (let col = 0; col < 9; col++) {
      const cell = findCell(row, col);
      if (!cell) continue;
      const piece = B[row][col];
      let pd = cell.querySelector('.piece');
      if (piece === '.') {
        if (pd) pd.remove();
      } else {
        const wantText = PIECE_SHOW[piece];
        const wantClass = 'piece ' + (piece === piece.toUpperCase() ? 'red' : 'black');
        if (!pd) {
          pd = document.createElement('div');
          pd.addEventListener('click', (e) => { e.stopPropagation(); onCellClick(row, col); });
          cell.appendChild(pd);
        }
        if (pd.textContent !== wantText) pd.textContent = wantText;
        if (pd.className !== wantClass) pd.className = wantClass;
      }
    }
  }
  // 清理高亮
  boardGridEl.querySelectorAll('.cell').forEach(c =>
    c.classList.remove('selected', 'legal-move', 'last-from', 'last-to', 'in-check', 'just-captured'));

  // 上一手高亮
  const lm = viewLastMove();
  if (lm) {
    const [sr, sc, er, ec] = lm;
    const fc = findCell(sr, sc), tc = findCell(er, ec);
    if (fc) fc.classList.add('last-from');
    if (tc) tc.classList.add('last-to');
  }

  // 将军高亮（只在实时局）
  if (state && state.in_check && reviewPly === null && !state.game_over) {
    const kingChar = state.current_player === 'red' ? 'K' : 'k';
    outer:
    for (let r = 0; r < 10; r++) {
      for (let c = 0; c < 9; c++) {
        if (B[r][c] === kingChar) {
          const kc = findCell(r, c);
          if (kc) kc.classList.add('in-check');
          break outer;
        }
      }
    }
  }

  // 复盘标记（棋盘角标 + 清单浮标）
  const rc = document.getElementById('review-chip');
  if (rc) rc.classList.toggle('show', reviewPly !== null);
  const rb = document.getElementById('review-badge');
  if (rb) {
    rb.classList.toggle('show', reviewPly !== null);
    if (reviewPly !== null) rb.textContent = '⏸ 复盘 · 第 ' + reviewPly + ' 手';
  }
}

// 落子动画：FLIP——从起点滑到落点（坐标已按缩放换算）
function animateMove(mv) {
  const [sr, sc, er, ec] = mv;
  const fromCell = findCell(sr, sc), toCell = findCell(er, ec);
  const pd = toCell && toCell.querySelector('.piece');
  if (!pd || !fromCell || !toCell) return;
  const fr = fromCell.getBoundingClientRect(), tr = toCell.getBoundingClientRect();
  const dx = (fr.left - tr.left) / S.scale, dy = (fr.top - tr.top) / S.scale;
  pd.style.transition = 'none';
  pd.style.transform = `translate(calc(-50% + ${dx}px), calc(-50% + ${dy}px))`;
  void pd.offsetWidth;
  pd.style.transition = 'transform 0.22s cubic-bezier(0.3,0.9,0.3,1)';
  pd.style.transform = 'translate(-50%,-50%)';
  setTimeout(() => {
    pd.style.transition = '';
    pd.style.transform = '';
    // 强制 reflow 让同一格子重复落子也能重播弹跳
    pd.classList.remove('just-landed');
    void pd.offsetWidth;
    pd.classList.add('just-landed');
  }, 220);
}

// ---------- 6. 推荐箭头 ----------
function cellCenterPx(col, row) {
  // viewBox 450×500 内的坐标
  const x = col * 50 + 25;
  const y = (cfg.flip ? row : 9 - row) * 50 + 25;
  return { x, y };
}
function drawArrow(mv) {
  const layer = document.getElementById('arrow-layer');
  if (!mv) { layer.innerHTML = ''; return; }
  const [sr, sc, er, ec] = mv;
  const p1 = cellCenterPx(sc, sr), p2 = cellCenterPx(ec, er);
  const ang = Math.atan2(p2.y - p1.y, p2.x - p1.x);
  const gap = 27, headLen = 24, halfW = 12;
  const x1 = p1.x + Math.cos(ang) * 12, y1 = p1.y + Math.sin(ang) * 12;
  const x2 = p2.x - Math.cos(ang) * gap, y2 = p2.y - Math.sin(ang) * gap;
  const hx = p2.x - Math.cos(ang) * (gap - headLen), hy = p2.y - Math.sin(ang) * (gap - headLen);
  const px = Math.cos(ang + Math.PI / 2) * halfW, py = Math.sin(ang + Math.PI / 2) * halfW;
  layer.innerHTML =
    `<line x1="${x1}" y1="${y1}" x2="${x2}" y2="${y2}" stroke="rgba(245,196,81,0.85)" stroke-width="11" stroke-linecap="round"/>` +
    `<polygon points="${p2.x - Math.cos(ang) * 6},${p2.y - Math.sin(ang) * 6} ${hx + px},${hy + py} ${hx - px},${hy - py}" fill="rgba(245,196,81,0.9)"/>`;
}
function parseUci(uci) {
  if (!uci || uci.length < 4) return null;
  const fc = uci.charCodeAt(0) - 97, fr = uci.charCodeAt(1) - 48;
  const tc = uci.charCodeAt(2) - 97, tr = uci.charCodeAt(3) - 48;
  if ([fc, fr, tc, tr].some(n => isNaN(n) || n < 0 || n > 9)) return null;
  return [fr, fc, tr, tc];
}

// ---------- 7. 评估条 / 引擎面板 / 走势图 ----------
const SPREAD = 550;              // 分数→条幅的尺度（≈半个车）
let evalInfo = null;             // {score, score_type, bestmove_uci, bestmove, stats}
let evalHistory = [];            // [{ply, score}] 按手数唯一（红方为正绝对分）

// 评估入档：同手数覆盖、乱序按 ply 插入。注意 ai_move 自带的分数是
// 「走子前局面」的评估（= 第 n-1 手后），须按 n-1 入档才与快速评估同口径。
function pushEval(ply, score) {
  if (!(ply >= 0) || !isFinite(score)) return;
  for (let i = evalHistory.length - 1; i >= 0; i--) {
    if (evalHistory[i].ply === ply) { evalHistory[i].score = score; return; }
    if (evalHistory[i].ply < ply) { evalHistory.splice(i + 1, 0, { ply, score }); return; }
  }
  evalHistory.push({ ply, score });
  if (evalHistory.length > 500) evalHistory.shift();
}
function evalAt(ply) {
  for (let i = evalHistory.length - 1; i >= 0; i--) {
    if (evalHistory[i].ply === ply) return evalHistory[i].score;
  }
  return undefined;
}

function currentEvalScore() {
  if (evalInfo && isFinite(evalInfo.score)) return evalInfo.score;
  return null;
}
let lastEvalShown = null;
function renderEval() {
  const s = currentEvalScore();
  const bar = document.getElementById('eval-bar');
  bar.classList.toggle('hidden-bar', !cfg.evalOn);
  const fill = document.getElementById('eval-fill');
  const numEl = document.getElementById('eval-num');
  const ep = document.getElementById('ep-eval');
  const hint = ep.querySelector('.hint');
  if (s === null) {
    fill.style.height = '50%'; fill.style.width = '50%';
    numEl.textContent = '0.00';
    ep.firstChild.nodeValue = '—';
    hint.textContent = '';
    ep.classList.remove('red-ahead', 'black-ahead');
  } else {
    const redPct = 50 + 50 * Math.tanh(s / SPREAD);
    if (cfg.layout === 'portrait') { fill.style.width = redPct + '%'; fill.style.height = '100%'; }
    else { fill.style.height = redPct + '%'; fill.style.width = '100%'; }
    const isMate = (evalInfo && evalInfo.score_type === 'mate') || Math.abs(s) >= 20000;
    const txt = isMate
      ? (s > 0 ? '红杀' : '黑杀')
      : (s > 0 ? '+' : (s < 0 ? '' : ' ')) + (s / 100).toFixed(2);
    numEl.textContent = txt;
    ep.firstChild.nodeValue = isMate ? (s > 0 ? '红逼杀' : '黑逼杀') : txt;
    hint.textContent = Math.abs(s) < 40 ? '均势' : (s > 0 ? '红优' : '黑优');
    ep.classList.toggle('red-ahead', s > 0);
    ep.classList.toggle('black-ahead', s < 0);
    // 分数变化时数字闪一下，提示局势变化
    if (lastEvalShown !== null && Math.abs(s - lastEvalShown) >= 30 && !isMate) {
      ep.classList.remove('eval-bump');
      void ep.offsetWidth;
      ep.classList.add('eval-bump');
      setTimeout(() => ep.classList.remove('eval-bump'), 500);
    }
  }
  lastEvalShown = s;
  // 推荐着法
  const bestEl = document.getElementById('ep-best-move');
  const bm = evalInfo && evalInfo.bestmove;
  if (bm) {
    const B = viewBoard();
    bestEl.textContent = moveToCn(B, bm) + '  ' + (evalInfo.bestmove_uci || '');
    drawArrow(cfg.arrow ? bm : null);
  } else {
    bestEl.textContent = '—';
    drawArrow(null);
  }
}
function renderEvalHist() {
  const svg = document.getElementById('eval-hist');
  const n = evalHistory.length;
  if (n < 2) {
    svg.innerHTML = `<line x1="0" y1="50" x2="100" y2="50" stroke="rgba(255,255,255,0.25)" stroke-dasharray="3 3" vector-effect="non-scaling-stroke"/>`;
    return;
  }
  const pts = evalHistory.map((e, i) => {
    const x = (i / (n - 1)) * 100;
    const y = 50 - Math.tanh(e.score / SPREAD) * 46;
    return `${x.toFixed(2)},${y.toFixed(2)}`;
  });
  const area = `0,50 ${pts.join(' ')} 100,50`;
  svg.innerHTML =
    `<polygon points="${area}" fill="rgba(232,84,74,0.20)"/>` +
    `<polyline points="${pts.join(' ')}" fill="none" stroke="rgba(245,196,81,0.9)" stroke-width="1.6" vector-effect="non-scaling-stroke"/>` +
    `<line x1="0" y1="50" x2="100" y2="50" stroke="rgba(255,255,255,0.28)" stroke-dasharray="3 3" vector-effect="non-scaling-stroke"/>`;
}
function renderEnginePanel() {
  const st = (evalInfo && evalInfo.stats) || (state && state.search_stats) || null;
  const set = (id, v) => { document.getElementById(id).textContent = v; };
  if (!st || st.source === 'none') {
    set('ep-depth', '—'); set('ep-nps', '—'); set('ep-nodes', '—');
  } else if (st.source === 'search' || st.source === 'search_timeout') {
    set('ep-depth', String(st.depth || '—'));
    set('ep-nps', st.nps ? (Math.round(st.nps / 1000) + ' knps') : '—');
    set('ep-nodes', st.nodes ? st.nodes.toLocaleString() : '—');
  } else {
    set('ep-depth', '库'); set('ep-nps', '—'); set('ep-nodes', '—');
  }
  set('ep-engine', (state && state.engine) || '—');
}

// ---------- 8. 计时钟（天天象棋：局时 + 步时 + 读秒） ----------
const clocks = {
  red: 0, black: 0, total: 0,          // 局时（每方剩余秒 / 初始秒）
  step: { red: 0, black: 0 },          // 当前步剩余秒（步时上限倒数）
  reading: { red: false, black: false }, // 是否进入读秒
  readLeft: { red: 0, black: 0 },      // 读秒剩余秒（每秒重置，超时判负）
  stepUsed: { red: 0, black: 0 },      // 本手已用秒（展示）
};
let clockTickTimer = null, clockLastTs = 0, lastClockPushSec = 0;
let pacingHold = false;   // 展示节奏补时中：不扣棋钟、不计步时

function clockFmt(sec) {
  if (!clocks.total) return '--:--';
  const s = Math.max(0, Math.round(sec));
  const m = Math.floor(s / 60);
  return String(m).padStart(2, '0') + ':' + String(s % 60).padStart(2, '0');
}
function renderClocks() {
  for (const side of ['red', 'black']) {
    const dig = document.getElementById('clock-' + side);
    const bar = document.getElementById('clockbar-' + side);
    const stepEl = document.getElementById('step-' + side);
    dig.textContent = clockFmt(clocks[side]);
    const frac = clocks.total ? Math.max(0, Math.min(1, clocks[side] / clocks.total)) : 1;
    bar.style.width = (frac * 100) + '%';
    dig.classList.toggle('low', !!clocks.total && clocks[side] <= 60);
    if (stepEl) {
      const reading = clocks.reading[side];
      const stepTxt = cfg.stepSec
        ? (reading ? '读秒 ' + Math.ceil(clocks.readLeft[side]) + 's'
                   : '步时 ' + Math.ceil(clocks.step[side]) + 's')
        : (clocks.stepUsed[side] ? '上步 ' + clocks.stepUsed[side].toFixed(1) + 's' : '步时 --');
      stepEl.textContent = stepTxt;
      stepEl.classList.toggle('reading', reading);
    }
  }
  // 行棋方高亮
  const turn = state ? state.current_player : 'red';
  document.getElementById('card-red').classList.toggle('active-side', turn === 'red' && !(state && state.game_over));
  document.getElementById('card-black').classList.toggle('active-side', turn === 'black' && !(state && state.game_over));
}
function startNewStep(side) {
  clocks.step[side] = cfg.stepSec;
  clocks.reading[side] = false;
  clocks.readLeft[side] = cfg.secondMin * 60;
  clocks.stepUsed[side] = 0;
  // 对方步时冻结（显示保留，不倒数）
}
function onTimeout(side) {
  if (!state || state.game_over) return;
  const d = { winner: side === 'red' ? 'black' : 'red', game_over: true,
              end_reason: 'timeout', board: state.board,
              move_history: state.move_history, last_move: state.last_move,
              current_player: state.current_player, in_check: false,
              search_stats: state.search_stats, engine: state.engine };
  onState(d, { animate: false });
  renderCommentary((side === 'red' ? '红方' : '黑方') + '超时判负！', 'mate');
}
function startClockTicker() {
  if (clockTickTimer) clearInterval(clockTickTimer);
  clockLastTs = Date.now();
  clockTickTimer = setInterval(() => {
    const now = Date.now();
    const dt = (now - clockLastTs) / 1000;
    clockLastTs = now;
    if (pacingHold) return;   // 黑方展示等待只影响观感，不扣棋钟
    if ((!clocks.total && !cfg.stepSec) || !state || state.game_over || reviewPly !== null) return;
    const side = state.current_player;
    // 局时倒数
    if (clocks.total) clocks[side] = Math.max(0, clocks[side] - dt);
    // 步时倒数（不读秒时）
    if (cfg.stepSec && !clocks.reading[side]) {
      clocks.step[side] = Math.max(0, clocks.step[side] - dt);
      if (clocks.step[side] <= 0) {
        if (cfg.secondMin > 0) {
          clocks.reading[side] = true;
          clocks.readLeft[side] = cfg.secondMin * 60;
          renderCommentary((side === 'red' ? '红方' : '黑方') + '进入读秒！', 'system');
        } else {
          onTimeout(side);   // 不读秒：步时用尽即超时判负
          return;
        }
      }
    }
    // 读秒：步时用尽后的本步最后时限（如 60 秒），归零判负
    if (clocks.reading[side]) {
      clocks.readLeft[side] -= dt;
      if (clocks.readLeft[side] <= 0) { onTimeout(side); return; }
    }
    clocks.stepUsed[side] += dt;
    // 局时归零判负
    if (clocks.total && clocks[side] <= 0) { onTimeout(side); return; }
    renderClocks();
    // 局时/步时每秒同步一次到房间，OBS 跟随端才能连续跳动（不是只在落子时跳）
    const sec = Math.floor(now / 1000);
    if (sec !== lastClockPushSec && (clocks.total || cfg.stepSec)) {
      lastClockPushSec = sec;
      schedulePush();
    }
  }, 250);
}
function resetClocks() {
  clocks.total = cfg.clockMin * 60;
  clocks.red = clocks.total;
  clocks.black = clocks.total;
  startNewStep('red'); startNewStep('black');
  renderClocks();
}

// ---------- 8b. 子力对比 + 俘虏区 ----------
const MAT_VAL = { K: 0, A: 2, B: 2, R: 9, H: 4, C: 4.5, P: 1 };
function renderMaterial() {
  const B = viewBoard();
  let red = 0, black = 0;
  for (let r = 0; r < 10; r++) {
    for (let c = 0; c < 9; c++) {
      const p = B[r][c];
      if (!p || p === '.') continue;
      const v = MAT_VAL[p.toUpperCase()] || 0;
      if (p === p.toUpperCase()) red += v; else black += v;
    }
  }
  const capR = [], capB = [];   // 红方吃掉的黑子 / 黑方吃掉的红子
  const mh = (state && state.move_history) || [];
  const upto = reviewPly === null ? mh.length : reviewPly;
  for (let i = 0; i < upto && i < mh.length; i++) {
    const cap = mh[i][4];
    if (!cap || cap === '.') continue;
    if (i % 2 === 0) capR.push(cap); else capB.push(cap);
  }
  const diff = red - black;
  const fmt = (d) => (d > 0 ? '+' : '') + (Math.round(d * 10) / 10);
  const mr = document.getElementById('mat-red'), mb = document.getElementById('mat-black');
  if (mr) {
    mr.textContent = diff > 0 ? fmt(diff) : '=';
    mr.classList.toggle('lead', diff > 0);
  }
  if (mb) {
    mb.textContent = diff < 0 ? fmt(-diff) : '=';
    mb.classList.toggle('lead', diff < 0);
  }
  const capsHtml = (arr) => arr.map(p => {
    const cls = (p === p.toUpperCase()) ? 'red' : 'black';
    return `<span class="cap-p ${cls}">${PIECE_SHOW[p] || ''}</span>`;
  }).join('');
  const cr = document.getElementById('caps-red'), cb = document.getElementById('caps-black');
  if (cr) cr.innerHTML = capsHtml(capR);
  if (cb) cb.innerHTML = capsHtml(capB);
}

// ---------- 9. 着法列表 + 走法质量徽章 ----------
// 评估跳变口径：gain = 本手后评估 − 本手前评估（换算到走子方视角，兵为单位）
// 妙手 ≥+1.0 / 好棋 ≥+0.35 / 本手 >-0.55 / 疑问手 >-1.6 / 败着 ≤-1.6
// （阈值含搜索噪声余量：相邻局面不同搜索的固有抖动约 ±0.3 兵，不能一抖就打「疑问手」）
function moveQuality(i) {
  const before = evalAt(i), after = evalAt(i + 1);
  if (before === undefined || after === undefined) return null;
  const moverRed = (i % 2 === 0);
  let gain = ((after - before) / 100) * (moverRed ? 1 : -1);
  gain = Math.max(-10, Math.min(10, gain));   // 杀棋分跳变截断
  if (gain >= 1.0) return 'brilliant';
  if (gain >= 0.35) return 'good';
  if (gain >= -0.55) return 'ok';
  if (gain >= -1.6) return 'mistake';
  return 'blunder';
}
const MQ_BADGE = {
  brilliant: '<i class="mq mq-brilliant" title="妙手">!!</i>',
  good: '<i class="mq mq-good" title="好棋">!</i>',
  mistake: '<i class="mq mq-mistake" title="疑问手">?</i>',
  blunder: '<i class="mq mq-blunder" title="败着">??</i>',
  ok: '',
};

function renderMoves() {
  const list = document.getElementById('moves-list');
  const moves = (state && state.move_history) || [];
  document.getElementById('move-count').textContent = moves.length + ' 手';
  const rows = [];
  for (let i = 0; i < notations.length; i += 2) {
    const no = Math.floor(i / 2) + 1;
    const red = notations[i] || '';
    const black = notations[i + 1] || '';
    const redPly = i + 1, blackPly = i + 2;
    const rowPly = black ? blackPly : redPly;
    const qR = MQ_BADGE[moveQuality(i)] || '';
    const qB = black ? (MQ_BADGE[moveQuality(i + 1)] || '') : '';
    rows.push(
      `<div class="mp-row" data-ply="${rowPly}">` +
      `<span class="mp-no">${no}.</span>` +
      `<span class="mp-red" data-ply="${redPly}">${red}${qR}</span>` +
      `<span class="mp-black" data-ply="${blackPly}">${black}${qB}</span></div>`);
  }
  list.innerHTML = rows.join('') || '<div style="padding:14px;color:var(--dim);font-size:20px">等待落子…</div>';
  list.querySelectorAll('.mp-row').forEach(row => {
    row.addEventListener('click', () => {
      const ply = parseInt(row.dataset.ply || '0', 10);
      if (ply > 0) { reviewPly = ply; renderAll(); }
    });
    // 高亮复盘行
    const redPly = parseInt(row.querySelector('.mp-red').dataset.ply, 10);
    if (reviewPly !== null && (reviewPly === redPly || reviewPly === redPly + 1)) row.classList.add('reviewing');
  });
  if (reviewPly === null) list.scrollTop = list.scrollHeight;
}

// ---------- 10. API 封装 ----------
const IS_LOCAL = (location.protocol === 'file:' || location.hostname === 'localhost' || location.hostname === '127.0.0.1');
const PAGE_DIR = location.pathname.replace(/\/[^/]*$/, '');
// 本地模式必须用「当前页面的 origin」而不是写死 localhost：
// 页面从 127.0.0.1 打开却 fetch localhost 会变成跨源请求，服务端会话
// cookie 不共享（?wasm=0 服务端引擎模式下每请求都是新对局）。
const LOCAL_ORIGIN = (location.protocol === 'file:') ? 'http://localhost:5000' : location.origin;
const API_BASE = IS_LOCAL ? (LOCAL_ORIGIN + '/api') : (PAGE_DIR + '/api');
const LIVE_BASE = IS_LOCAL ? (LOCAL_ORIGIN + '/live') : (PAGE_DIR + '/live');

async function api(path, body, method) {
  const r = await fetch(API_BASE + '/' + path, {
    method: method || (body ? 'POST' : 'GET'),
    headers: { 'Content-Type': 'application/json' },
    body: body ? JSON.stringify(body) : undefined,
  });
  return r.json();
}

// ---------- 11. 特效 ----------
const fxCanvas = document.getElementById('fx-canvas');
const fxCtx = fxCanvas.getContext('2d');
let particles = [];
function burst(x, y, color, count) {
  for (let i = 0; i < (count || 18); i++) {
    const ang = Math.random() * Math.PI * 2;
    const sp = 3 + Math.random() * 9;
    particles.push({
      x, y, vx: Math.cos(ang) * sp, vy: Math.sin(ang) * sp - 3,
      life: 1, decay: 0.02 + Math.random() * 0.03,
      size: 3 + Math.random() * 5, color,
    });
  }
  if (particles.length) startFx();
}
function confetti() {
  for (let i = 0; i < 90; i++) {
    particles.push({
      x: Math.random() * S.w, y: -20 - Math.random() * 200,
      vx: (Math.random() - 0.5) * 4, vy: 3 + Math.random() * 5,
      life: 1, decay: 0.004 + Math.random() * 0.006,
      size: 5 + Math.random() * 7,
      color: ['#f5c451', '#e8544a', '#7fa8e8', '#8ee6b8', '#fff'][Math.floor(Math.random() * 5)],
    });
  }
  startFx();
}
let fxRunning = false;
function startFx() {
  if (fxRunning) return;
  fxRunning = true;
  requestAnimationFrame(fxTick);
}
function fxTick() {
  fxCtx.clearRect(0, 0, S.w, S.h);
  particles = particles.filter(p => p.life > 0);
  for (const p of particles) {
    p.x += p.vx; p.y += p.vy; p.vy += 0.22; p.life -= p.decay;
    fxCtx.globalAlpha = Math.max(0, p.life);
    fxCtx.fillStyle = p.color;
    fxCtx.fillRect(p.x, p.y, p.size, p.size);
  }
  fxCtx.globalAlpha = 1;
  if (particles.length) requestAnimationFrame(fxTick);
  else fxRunning = false;
}
function cellBurst(mv, captured) {
  const [, , er, ec] = mv;
  const cell = findCell(er, ec);
  if (!cell) return;
  const r = cell.getBoundingClientRect(), s = stageEl.getBoundingClientRect();
  const x = (r.left - s.left) / S.scale, y = (r.top - s.top) / S.scale;
  if (captured) burst(x + r.width / (2 * S.scale), y + r.height / (2 * S.scale), '#ff7a5c', 22);
}
function flashCheck() {
  const el = document.getElementById('check-flash');
  el.classList.remove('show');
  void el.offsetWidth;
  el.classList.add('show');
  const b = document.getElementById('board');
  if (b) {
    b.classList.remove('check-pulse');
    void b.offsetWidth;
    b.classList.add('check-pulse');
    setTimeout(() => b.classList.remove('check-pulse'), 650);
  }
}
function shakeScreen(big) {
  const w = document.getElementById('board-wrap');
  if (!w) return;
  const cls = big ? 'shake-big' : 'shake';
  w.classList.remove('shake', 'shake-big');
  void w.offsetWidth;
  w.classList.add(cls);
  setTimeout(() => w.classList.remove(cls), big ? 550 : 300);
}

// ---------- 12. 游戏控制 ----------
let state = null;
let reviewPly = null;
let lastMoveAt = 0;
let lastMoveCount = -1;
let lastAnimatedKey = '';
let gameToken = 0;
let autoRunning = false;
let evalBusy = false, evalQueued = false;
let pendingPush = false;

function setBoot(on, text) {
  const b = document.getElementById('boot');
  b.classList.toggle('active', !!on);
  if (text) document.getElementById('boot-text').textContent = text;
}

function applyNames() {
  document.getElementById('title-main').textContent = cfg.title;
  const subEl = document.getElementById('sub-text');
  if (subEl) subEl.textContent = cfg.sub;
  updateOpening();
  document.getElementById('name-red').textContent = cfg.nameRed;
  document.getElementById('name-black').textContent = cfg.nameBlack;
  const audience = cfg.mode === 'audience';
  const team = cfg.mode === 'team';
  document.getElementById('sub-red').textContent = team ? '红方组 · 观众票选'
    : audience ? (cfg.humanSide === 'red' ? '观众票选' : '电脑')
    : (cfg.mode === 'auto' ? '电脑 · 自动对弈' : (cfg.humanSide === 'red' ? '玩家' : '电脑'));
  document.getElementById('sub-black').textContent = team ? '黑方组 · 观众票选'
    : audience ? (cfg.humanSide === 'black' ? '观众票选' : '电脑')
    : (cfg.mode === 'auto' ? '电脑 · 自动对弈' : (cfg.humanSide === 'black' ? '玩家' : '电脑'));
  const badge = document.getElementById('ai-badge');
  if (badge) badge.textContent = team ? 'AI 解说 · 分组对弈'
    : (audience ? 'AI 解说 · 观众投票' : 'AI 解说');
}

function renderAll() {
  renderBoard();
  renderMoves();
  renderEval();
  renderEvalHist();
  renderEnginePanel();
  renderClocks();
  renderMaterial();
  updateOpening();
}

// —— 评估请求（快速评估：只搜索不落子） ——
function requestEval() {
  if (!cfg.evalOn || cfg.mode === 'follow') return;
  if (evalBusy) { evalQueued = true; return; }
  evalBusy = true;
  api('eval', { think_ms: cfg.evalMs }).then(d => {
    evalBusy = false;
    if (d && d.success) {
      evalInfo = {
        score: d.score, score_type: d.score_type || 'cp',
        bestmove: d.bestmove, bestmove_uci: d.bestmove_uci, stats: d.stats,
      };
      pushEval((state && state.move_history || []).length, d.score);
      renderEval();
      renderEvalHist();
      renderMoves();          // 质量徽章随评估到达补标
      // 热点评测：上一手被判定为妙手/败着 → 立即补一条解说
      const qHot = moveQuality(((state && state.move_history) || []).length - 1);
      if (qHot === 'blunder' || qHot === 'brilliant') requestCommentary(qHot, {});
      schedulePush();
    }
    if (evalQueued) { evalQueued = false; requestEval(); }
  }).catch(() => { evalBusy = false; });
}

// —— 状态落地（本地对局与跟随模式共用） ——
function onState(S2, opts) {
  opts = opts || {};
  const prevLen = lastMoveCount;
  state = S2;
  rebuildDerived(S2.move_history || []);
  const n = (S2.move_history || []).length;
  const isNew = n === prevLen + 1;

  let lastCaptured = false;
  if (isNew && reviewPly === null) {
    const mv = S2.last_move;
    // 步时：本手用时 = 距上一手的时间差（秒），显示在走子方卡片下
    const moverSide = (n % 2 === 1) ? 'red' : 'black';
    if (lastMoveAt > 0) {
      const stepEl = document.getElementById('step-' + moverSide);
      if (stepEl) stepEl.textContent = '上步 ' + ((Date.now() - lastMoveAt) / 1000).toFixed(1) + 's';
    }
    lastMoveAt = Date.now();
    // 新一步：重置刚走完方的步时/读秒，并启动下一步行棋方的步时
    startNewStep(moverSide);
    if (state && !state.game_over) startNewStep(state.current_player);
    if (mv) {
      // 吃子判定：本手走子前的目标格有子（跟随模式同样成立，不依赖 opts）
      const before = boardsByPly[Math.max(0, n - 1)] || INITIAL_BOARD;
      lastCaptured = !!(before[mv[2]] && before[mv[2]][mv[3]] !== '.');
      if (opts.animate !== false) {
        requestAnimationFrame(() => {
          animateMove(mv);
          cellBurst(mv, lastCaptured);
          if (lastCaptured) shakeScreen(false);
          if (S2.in_check) flashCheck();
          SoundFX.play(S2.in_check ? 'check' : (lastCaptured ? 'capture' : 'move'));
          const lastCn = notations[notations.length - 1] || '';
          VoiceFX.speak(lastCn, 'move');   // 低优先级：正在解说时静默跳过
          showToast(lastCn);
        });
      }
    }
    // AI 解说触发：终局/将军/吃子立即，普通局面每 6 手一次
    // （妙手/败着待评估到达后由 requestEval 补报，见下）
    if (opts.fromFollow !== true) {
      let ev = null;
      if (S2.game_over) ev = 'mate';
      else if (S2.in_check) ev = 'check';
      else if (lastCaptured) ev = 'capture';
      else if (n > 0 && n % 6 === 0) ev = 'periodic';
      if (ev) requestCommentary(ev, {});
    }
  }
  lastMoveCount = n;
  if (isNew && reviewPly !== null && reviewPly >= n) reviewPly = null;

  // 评估：仅当本响应就是一次真实搜索（ai_move）才采信其分数；
  // 人类落子响应里的 search_stats 是上一步搜索的残留，必须另行快速评估
  const st = S2.search_stats;
  const stScored = opts.useSearchScore === true && st && typeof st.score === 'number' &&
    (st.source === 'search' || st.source === 'search_timeout') && isFinite(st.score);
  if (stScored) {
    // 保留上一条推荐着法，直到新的快速评估到达（避免面板/箭头闪成「—」）
    evalInfo = {
      score: st.score, score_type: 'cp',
      bestmove: evalInfo && evalInfo.bestmove,
      bestmove_uci: evalInfo && evalInfo.bestmove_uci,
      stats: st,
    };
    // ai 搜索分 = 根节点最优子节点值 = 「走子后局面」（第 n 手后）的搜索值，
    // 与快速评估同属第 n 手，入档 n（后到的快速评估会覆盖它取更精确值）
    pushEval(n, st.score);
  }
  if (cfg.mode === 'auto' || opts.forceEval) {
    setTimeout(requestEval, 120);   // 异步刷新推荐箭头
  } else if (!stScored && !opts.fromFollow) {
    setTimeout(requestEval, 120);
  }

  renderAll();
  schedulePush();

  // 终局
  if (S2.game_over && reviewPly === null) {
    const title = S2.winner === 'draw' ? '和 棋' : (S2.winner === 'red' ? '红方胜' : '黑方胜');
    const whyMap = {
      checkmate: '将杀', resign: '认输', perpetual_check: '长将判负',
      mutual_check: '互长将判和', repetition: '三次重复', '60_moves': '自然限着',
      stalemate: '困毙', agreed_draw: '协商和棋', timeout: '超时判负',
    };
    document.getElementById('mate-title').textContent = title;
    document.getElementById('mate-sub').textContent = whyMap[S2.end_reason] || '';
    document.getElementById('mate-overlay').classList.add('show');
    confetti();
    shakeScreen(true);
    SoundFX.play('win');
    VoiceFX.speak(title, 'mate');
    if (cfg.autoNew && (cfg.mode === 'auto' || cfg.mode === 'audience' || cfg.mode === 'team')) {
      const tk = ++gameToken;
      const modeAtMate = cfg.mode;
      setTimeout(() => {
        if (tk !== gameToken || cfg.mode !== modeAtMate) return;
        newGame().then(() => {
          if (cfg.mode === 'auto') {
            autoRunning = true;
            setAutoUI(true);
            autoLoop();
          } else if (cfg.mode === 'audience') {
            audienceRunning = true;
            startAudienceLoop();
          } else if (cfg.mode === 'team') {
            audienceRunning = true;
            startTeamLoop();
          }
        });
      }, 6000);   // 与 auto 模式一致：留 6 秒展示终局画面/战报
    }
  } else {
    document.getElementById('mate-overlay').classList.remove('show');
  }
}

// —— 走子交互（人机模式） ——
let selected = null, legal = [];

async function onCellClick(row, col) {
  if (cfg.mode !== 'play' || reviewPly !== null) return;
  if (!state || state.game_over) return;
  const isHumanTurn = state.current_player === cfg.humanSide;
  if (!isHumanTurn) return;

  if (selected) {
    const hit = legal.find(m => m.to[0] === row && m.to[1] === col);
    if (hit) {
      const [sr, sc] = [selected.row, selected.col];
      selected = null; legal = [];
      const d = await api('move', { start_row: sr, start_col: sc, end_row: row, end_col: col });
      if (d && d.success) {
        onState(d, { captured: d.captured && d.captured !== '.' });
        if (!d.game_over && d.current_player !== cfg.humanSide) aiRespond();
      }
      return;
    }
  }
  const piece = (state.board[row] || [])[col];
  if (piece && piece !== '.') {
    const isRed = piece === piece.toUpperCase();
    const mine = (state.current_player === 'red' && isRed) || (state.current_player === 'black' && !isRed);
    if (mine) {
      if (selected && selected.row === row && selected.col === col) {
        selected = null; legal = [];
      } else {
        selected = { row, col };
        const d = await api('legal_moves', { row, col });
        legal = (d && d.moves) || [];
      }
      renderBoard();
      if (selected) {
        const c0 = findCell(row, col);
        if (c0) c0.classList.add('selected');
        legal.forEach(m => {
          const c = findCell(m.to[0], m.to[1]);
          if (c) c.classList.add('legal-move');
        });
      }
      return;
    }
  }
  selected = null; legal = [];
  renderBoard();
}

function masterModeOn() {
  return cfg.masterMode === 'random' || cfg.masterMode === 'cycle';
}
// 引擎搜索时谱库下拉不生效：置灰避免误解
function syncPoolEnabled() {
  const el = document.getElementById('sel-pool');
  if (el) el.disabled = !masterModeOn();
}
async function liveSettings() {
  await api('settings', {
    search_depth: cfg.depth,
    thinking_time: cfg.thinkSec,
    // 大师库命中时按同一预算等待，避免秒走
    book_think_time: cfg.thinkSec,
  });
}
async function liveAiMove() {
  return masterModeOn()
    ? api('master_move', { mode: cfg.masterMode, pool: cfg.bookPool,
                           think: cfg.thinkSec })
    : api('ai_move', {});
}

async function aiRespond() {
  const tk = gameToken;
  const startedAt = Date.now();
  const side = state ? state.current_player : cfg.humanSide;
  setBoot(true, 'AI 思考中…');
  try {
    await liveSettings();
    if (tk !== gameToken) return;
    const d = await liveAiMove();
    if (tk !== gameToken) return;
    if (d && d.success) {
      await waitMinStep(startedAt, side);
      if (tk !== gameToken) return;
      onState(d, { captured: d.captured && d.captured !== '.', useSearchScore: true });
    }
  } catch (e) { console.error('aiRespond', e); }
  finally { setBoot(false); }
}

// —— 自动对弈 ——
async function autoLoop() {
  const tk = gameToken;
  while (autoRunning && tk === gameToken && state && !state.game_over) {
    const startedAt = Date.now();
    const side = state.current_player;
    try {
      await liveSettings();
      if (!autoRunning || tk !== gameToken) break;
      const d = await liveAiMove();
      if (tk !== gameToken) break;
      if (!d || !d.success) break;
      await waitMinStep(startedAt, side);
      if (tk !== gameToken) break;
      onState(d, { captured: d.captured && d.captured !== '.', useSearchScore: true });
    } catch (e) { console.error('autoLoop', e); break; }
    if (state && state.game_over) break;
    await sleep(cfg.autoDelay);
  }
}
function sleep(ms) { return new Promise(r => setTimeout(r, ms)); }
// 每步最短“展示”时长：红黑可分开，仅影响观感。
// 引擎强度（depth/thinkSec）红黑完全一致；补时不计棋钟、不计步时。
async function waitMinStep(startedAt, side) {
  const min = (side === 'black') ? cfg.minStepBlackMs : cfg.minStepMs;
  const left = min - (Date.now() - startedAt);
  if (left <= 0) return;
  pacingHold = true;
  try { await sleep(left); }
  finally { pacingHold = false; }
}

function setAutoUI(on) {
  document.getElementById('btn-auto').textContent = on ? '停止自动对弈' : '开始自动对弈';
}

async function newGame() {
  gameToken++;
  autoRunning = false;
  audienceRunning = false;
  setAutoUI(false);
  const vs = document.getElementById('vote-strip');
  if (vs) vs.classList.remove('show');
  selected = null; legal = [];
  reviewPly = null;
  evalInfo = null;
  evalHistory = [];
  lastMoveCount = -1;
  lastMoveAt = 0;
  commentaryPly = -1;
  lastDrawSeq = 0;
  fetch(LIVE_BASE + '/draw/decision', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ room: cfg.room, action: 'clear' }),
  }).catch(() => {});
  const sr = document.getElementById('step-red'), sb = document.getElementById('step-black');
  if (sr) sr.textContent = '上步 --';
  if (sb) sb.textContent = '上步 --';
  resetClocks();
  document.getElementById('mate-overlay').classList.remove('show');
  const d = await api('new_game', {});
  if (d) {
    onState(d, { animate: false, fromFollow: false });
  }
  // 人类执黑：AI 先走
  if (cfg.mode === 'play' && cfg.humanSide === 'black') aiRespond();
  if (cfg.mode === 'auto') {
    autoRunning = true;
    setAutoUI(true);
    autoLoop();
  }
}

// ---------- 13. 房间同步（OBS 浏览器源跟随） ----------
function pushPayload() {
  return {
    room: cfg.room,
    ts: Date.now(),
    state: state,
    meta: {
      title: cfg.title, sub: cfg.sub,
      nameRed: cfg.nameRed, nameBlack: cfg.nameBlack,
      theme: cfg.theme, layout: cfg.layout, flip: cfg.flip,
      platform: cfg.platform, safeTop: cfg.safeTop, safeBottom: cfg.safeBottom,
      clock: {
        red: clocks.red, black: clocks.black, total: clocks.total,
        stepSec: cfg.stepSec, secondMin: cfg.secondMin,
        stepRed: clocks.step.red, stepBlack: clocks.step.black,
        readingRed: clocks.reading.red, readingBlack: clocks.reading.black,
        readLeftRed: clocks.readLeft.red, readLeftBlack: clocks.readLeft.black,
      },
      commentary: lastCommentaryText ? { text: lastCommentaryText } : null,
      eval: evalInfo ? {
        score: evalInfo.score, score_type: evalInfo.score_type,
        bestmove: evalInfo.bestmove, bestmove_uci: evalInfo.bestmove_uci,
      } : null,
    },
  };
}
function schedulePush() {
  if (cfg.mode === 'follow' || !state) return;
  if (pendingPush) return;
  pendingPush = true;
  setTimeout(async () => {
    pendingPush = false;
    try {
      await fetch(LIVE_BASE + '/push', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(pushPayload()),
      });
    } catch (e) { /* 无服务器部署（file://）：静默 */ }
  }, 120);
}

let followLastJson = '';
let signalLost = false;
async function followTick() {
  if (cfg.mode !== 'follow') return;
  try {
    const r = await fetch(LIVE_BASE + '/pull?room=' + encodeURIComponent(cfg.room) + '&_=' + Date.now());
    const d = await r.json();
    // 导播端停推/房间为空：输出端显示等待信号，而不是定格旧画面（不触发 TTS）
    const cb = document.getElementById('commentary-text');
    // stale 由服务端判定（跨机时钟不同步时本地比较会误报）；老服务无此字段时用本地兜底
    const stale = (typeof d.stale === 'boolean') ? d.stale
      : !!(d && d.ts && (Date.now() / 1000 - d.ts) > 8);
    if (d && stale && cb) {
      signalLost = true;
      cb.textContent = '直播信号中断，等待恢复…';
      followLastJson = '';   // 信号恢复后强制重渲染
      setTimeout(followTick, 450);
      return;
    }
    if (!d || !d.state) {
      signalLost = true;
      if (cb) cb.textContent = '等待直播信号…';
      setTimeout(followTick, 450);
      return;
    }
    {
      if (signalLost) {
        signalLost = false;
        if (cb) cb.textContent = '直播已恢复';
        lastCommentaryText = '';   // 后续解说可正常刷新
      }
      const j = JSON.stringify(d.state) + JSON.stringify(d.meta || {});
      if (j !== followLastJson) {
        followLastJson = j;
        const meta = d.meta || {};
        if (meta.title) cfg.title = meta.title;
        if (meta.sub) cfg.sub = meta.sub;
        if (meta.nameRed) cfg.nameRed = meta.nameRed;
        if (meta.nameBlack) cfg.nameBlack = meta.nameBlack;
        if (meta.theme && meta.theme !== cfg.theme) { cfg.theme = meta.theme; applyTheme(); }
        if (meta.layout && meta.layout !== cfg.layout) { cfg.layout = meta.layout; fitStage(); buildBoardCells(); }
        // 平台/安全区：仅当输出端 URL 未显式指定时跟随导播端
        if (meta.platform && PARAMS.get('platform') === null && PARAMS.get('douyin') === null
            && meta.platform !== cfg.platform) {
          cfg.platform = meta.platform;
          if (typeof meta.safeTop === 'number') cfg.safeTop = meta.safeTop;
          if (typeof meta.safeBottom === 'number') cfg.safeBottom = meta.safeBottom;
          applyPlatform();
          fitStage();
          buildBoardCells();
        }
        if (typeof meta.flip === 'boolean' && meta.flip !== cfg.flip) { cfg.flip = meta.flip; buildBoardCells(); }
        if (meta.clock && meta.clock.total) {
          clocks.total = meta.clock.total;
          clocks.red = meta.clock.red; clocks.black = meta.clock.black;
          if (typeof meta.clock.stepSec === 'number') cfg.stepSec = meta.clock.stepSec;
          if (typeof meta.clock.secondMin === 'number') cfg.secondMin = meta.clock.secondMin;
          clocks.step.red = meta.clock.stepRed || 0;
          clocks.step.black = meta.clock.stepBlack || 0;
          clocks.reading.red = !!meta.clock.readingRed;
          clocks.reading.black = !!meta.clock.readingBlack;
          clocks.readLeft.red = meta.clock.readLeftRed || 0;
          clocks.readLeft.black = meta.clock.readLeftBlack || 0;
          clockLastTs = Date.now();
        }
        if (meta.eval) {
          evalInfo = meta.eval;
          pushEval((d.state.move_history || []).length, meta.eval.score);
        }
        if (meta.commentary && meta.commentary.text
            && meta.commentary.text !== lastCommentaryText) {
          renderCommentary(meta.commentary.text, 'commentary');
        }
        applyNames();
        onState(d.state, { animate: true, fromFollow: true, useSearchScore: false, captured: true });
      }
    }
  } catch (e) { /* 服务器暂不可达 */ }
  setTimeout(followTick, 450);
}

// ---------- 14. 控制台 ----------
function applyTheme() {
  document.body.classList.toggle('theme-wood', cfg.theme === 'wood');
  document.body.classList.toggle('theme-festive', cfg.theme === 'festive');
  document.body.classList.toggle('theme-ttxq', cfg.theme === 'ttxq');
}
function applyUiMode() {
  const ui0 = PARAMS.get('ui') === '0' || PARAMS.get('ui') === 'false';
  document.body.classList.toggle('ui0', ui0);
}

// 和棋终局（全局：主播按钮与观众提和接受共用）
function finishAsDraw(reasonText) {
  if (!state || state.game_over) return;
  state.game_over = true;
  state.winner = 'draw';
  state.end_reason = 'agreed_draw';
  gameToken++;                 // 停掉自动对弈/观众循环
  autoRunning = false;
  audienceRunning = false;
  setAutoUI(false);
  renderAll();
  schedulePush();   // 同步和棋终局到 OBS 跟随端
  document.getElementById('mate-title').textContent = '和 棋';
  document.getElementById('mate-sub').textContent = reasonText || '协商和棋';
  document.getElementById('mate-overlay').classList.add('show');
  confetti();
  renderCommentary('和棋，双方协商和棋', 'mate');
  // 悔棋按钮：WASM 模式需同步清掉服务端的和棋标志
  const tb = document.getElementById('btn-back');
  if (tb && !tb.dataset.drawWrapped) {
    tb.dataset.drawWrapped = '1';
    tb.addEventListener('click', () => {
      fetch(API_BASE + '/draw', {
        method: 'POST', credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ action: 'cancel' }),
      }).catch(() => {});
    });
  }
}

function wireConsole() {
  const $ = (id) => document.getElementById(id);
  $('btn-new').addEventListener('click', () => {
    if (cfg.mode === 'follow') return;   // 跟随模式是纯渲染端，不对局
    newGame();
  });
  $('btn-back').addEventListener('click', async () => {
    if (cfg.mode === 'follow') return;
    const d = await api('takeback', { count: 1 });
    if (d && d.success) {
      lastMoveCount = (d.move_history || []).length + 1;  // 防止误播放动画
      onState(d, { animate: false });
    }
  });
  $('btn-resign').addEventListener('click', async () => {
    if (cfg.mode === 'follow') return;
    const d = await api('resign', { player: cfg.humanSide });
    if (d && d.success) onState(d, { animate: false });
  });
$('btn-draw').addEventListener('click', async () => {
  if (cfg.mode === 'follow' || !state || state.game_over) return;
  const d = await api('draw', { action: 'accept', player: cfg.humanSide });
  if (d && d.success) finishAsDraw('协商和棋');
});
  $('btn-auto').addEventListener('click', toggleAuto);
  $('sel-mode').addEventListener('change', async (e) => {
    cfg.mode = e.target.value;
    audienceRunning = false;
    gameToken++;
    applyNames();
    if (cfg.mode === 'follow') {
      autoRunning = false; gameToken++;
      followLastJson = '';
      followTick();
    } else {
      await newGame();
    }
  });
  $('sel-side').addEventListener('change', (e) => {
    cfg.humanSide = e.target.value;
    applyNames();
    if (cfg.mode === 'play' && state && !state.game_over && state.current_player !== cfg.humanSide) aiRespond();
  });
  $('sel-think').addEventListener('change', (e) => { cfg.thinkSec = parseFloat(e.target.value) || 3; });
  $('sel-master').addEventListener('change', (e) => {
    cfg.masterMode = ['random', 'cycle'].includes(e.target.value) ? e.target.value : 'off';
    syncPoolEnabled();
  });
  $('sel-pool').addEventListener('change', (e) => {
    cfg.bookPool = e.target.value === 'classic' ? 'classic' : 'master';
  });
  $('sel-depth').addEventListener('change', (e) => { cfg.depth = parseInt(e.target.value, 10) || 4; });
  $('sel-clock').addEventListener('change', (e) => {
    cfg.clockMin = parseFloat(e.target.value) || 0;
    resetClocks();
    schedulePush();
  });
  $('sel-step').addEventListener('change', (e) => {
    cfg.stepSec = parseFloat(e.target.value) || 0;
    resetClocks();
    schedulePush();
  });
  $('sel-second').addEventListener('change', (e) => {
    cfg.secondMin = parseFloat(e.target.value) || 0;
    resetClocks();
    schedulePush();
  });
  $('sel-minstep').addEventListener('change', (e) => {
    cfg.minStepMs = parseInt(e.target.value, 10) || 0;
    schedulePush();
  });
  $('sel-minstep-black').addEventListener('change', (e) => {
    cfg.minStepBlackMs = parseInt(e.target.value, 10) || 0;
    schedulePush();
  });

  const textBind = (id, key, after) => {
    $(id).addEventListener('input', (e) => {
      cfg[key] = e.target.value;
      applyNames();
      schedulePush();
      if (after) after();
    });
  };
  textBind('in-title', 'title');
  textBind('in-sub', 'sub');
  textBind('in-red', 'nameRed');
  textBind('in-black', 'nameBlack');
  textBind('in-room', 'room');

  $('sel-theme').addEventListener('change', (e) => {
    cfg.theme = e.target.value;
    applyTheme();
    schedulePush();
  });
  $('sel-layout').addEventListener('change', (e) => {
    cfg.layout = e.target.value;
    fitStage();
    buildBoardCells();
    renderAll();
    schedulePush();
  });
  $('sel-safe').addEventListener('change', (e) => {
    if (cfg.platform !== 'douyin') return;
    cfg.safeBottom = parseFloat(e.target.value) || 320;
    applyPlatform();
    fitStage();
    buildBoardCells();
    schedulePush();
  });
  $('sel-platform').addEventListener('change', (e) => {
    cfg.platform = e.target.value;
    if (cfg.platform === 'douyin') {
      cfg.layout = 'portrait';
      $('sel-layout').value = 'portrait';
      if (!cfg.voice || !cfg.toast) {
        cfg.voice = true; cfg.toast = true;
        $('ck-voice').checked = true; $('ck-toast').checked = true;
        VoiceFX.enabled = true;
      }
    }
    cfg.safeTop = pnum('safe_top', cfg.platform === 'douyin' ? 170 : 0);
    cfg.safeBottom = pnum('safe_bottom',
      cfg.platform === 'douyin' ? (cfg.layout === 'portrait' ? 470 : 110) : 0);
    applyPlatform();
    fitStage();
    buildBoardCells();
    renderAll();
    schedulePush();
  });
  $('ck-arrow').addEventListener('change', (e) => {
    cfg.arrow = e.target.checked;
    renderEval();
    schedulePush();
  });
  $('ck-eval').addEventListener('change', (e) => {
    cfg.evalOn = e.target.checked;
    renderEval();
    if (cfg.evalOn) requestEval();
    schedulePush();
  });
  $('ck-sound').addEventListener('change', (e) => {
    cfg.sound = e.target.checked;
    SoundFX.enabled = cfg.sound;
  });
  $('ck-voice').addEventListener('change', (e) => {
    cfg.voice = e.target.checked;
    VoiceFX.enabled = cfg.voice;
    if (cfg.voice) VoiceFX.speak('语音报谱已开启');
  });
  $('sel-tts').addEventListener('change', (e) => {
    cfg.ttsEngine = e.target.value;
    VoiceFX.stopAll();
    if (cfg.voice) VoiceFX.speak('语音报谱已开启');
  });
  $('sel-tts-voice').addEventListener('change', (e) => {
    cfg.ttsVoice = e.target.value;
    VoiceFX.stopAll();
    if (cfg.voice) VoiceFX.speak('音色已切换');
  });
  $('btn-tts-warm').addEventListener('click', () => {
    const btn = $('btn-tts-warm');
    btn.textContent = '预热中…';
    fetch(LIVE_BASE + '/tts/prewarm', { method: 'POST' })
      .then(r => r.json()).then(d => {
        btn.textContent = '已预热 ' + (d.done || 0) + ' 条';
        setTimeout(() => { btn.textContent = '预热语音缓存'; }, 2000);
      }).catch(() => {
        btn.textContent = '预热失败';
        setTimeout(() => { btn.textContent = '预热语音缓存'; }, 2000);
      });
  });
  $('ck-toast').addEventListener('change', (e) => {
    cfg.toast = e.target.checked;
    if (cfg.toast) showToast('字幕已开启');
  });
  $('ck-flip').addEventListener('change', (e) => {
    cfg.flip = e.target.checked;
    buildBoardCells();
    renderAll();
    schedulePush();
  });
  $('ck-autonew').addEventListener('change', (e) => { cfg.autoNew = e.target.checked; });
  $('btn-copy-url').addEventListener('click', () => {
    const q = new URLSearchParams({
      ui: '0', mode: 'follow', room: cfg.room,
      platform: cfg.platform, layout: cfg.layout, theme: cfg.theme,
      safe_top: String(cfg.safeTop), safe_bottom: String(cfg.safeBottom),
    });
    const u = location.origin + location.pathname + '?' + q.toString();
    (navigator.clipboard ? navigator.clipboard.writeText(u) : Promise.reject())
      .then(() => { $('btn-copy-url').textContent = '已复制 ✓'; setTimeout(() => { $('btn-copy-url').textContent = '复制 OBS 输出地址'; }, 1600); })
      .catch(() => { window.prompt('复制此地址到 OBS 浏览器源：', u); });
  });
  $('console-toggle').addEventListener('click', () => {
    fitConsole();
    document.getElementById('console').classList.toggle('open');
  });

  // 回填当前配置
  $('sel-mode').value = cfg.mode;
  $('sel-side').value = cfg.humanSide;
  $('sel-think').value = String(cfg.thinkSec);
  $('sel-master').value = ['random', 'cycle'].includes(cfg.masterMode) ? cfg.masterMode : 'off';
  $('sel-pool').value = cfg.bookPool === 'classic' ? 'classic' : 'master';
  syncPoolEnabled();
  $('sel-depth').value = String(cfg.depth);
  $('sel-clock').value = String(cfg.clockMin);
  $('sel-step').value = String(cfg.stepSec);
  $('sel-second').value = String(cfg.secondMin);
  $('sel-minstep').value = String(cfg.minStepMs);
  $('sel-minstep-black').value = String(cfg.minStepBlackMs);
  $('in-title').value = cfg.title;
  $('in-sub').value = cfg.sub;
  $('in-red').value = cfg.nameRed;
  $('in-black').value = cfg.nameBlack;
  $('in-room').value = cfg.room;
  $('sel-theme').value = cfg.theme;
  $('sel-layout').value = cfg.layout;
  $('sel-platform').value = cfg.platform;
  $('sel-safe').value = String(Math.round(cfg.safeBottom));
  $('ck-arrow').checked = cfg.arrow;
  $('ck-eval').checked = cfg.evalOn;
  $('ck-sound').checked = cfg.sound;
  $('ck-voice').checked = cfg.voice;
  $('sel-tts').value = cfg.ttsEngine;
  $('sel-tts-voice').value = cfg.ttsVoice;
  $('ck-toast').checked = cfg.toast;
  $('ck-flip').checked = cfg.flip;
  $('ck-autonew').checked = cfg.autoNew;
}

// ---------- 14b. 快捷键 / 防误触锁定 / 战报卡片 ----------
cfg.lock = pbool('lock', false);

function toggleAuto() {
  const sel = document.getElementById('sel-mode');
  if (cfg.mode === 'audience' || cfg.mode === 'team') {
    audienceRunning = false;
    gameToken++;
  }
  if (cfg.mode !== 'auto') {
    cfg.mode = 'auto';
    if (sel) sel.value = 'auto';
    applyNames();
    if (!state || state.game_over) { newGame(); return; }
  }
  if (autoRunning) {
    autoRunning = false; gameToken++; setAutoUI(false);
  } else {
    if (!state || state.game_over) { newGame(); return; }
    autoRunning = true; gameToken++; setAutoUI(true); autoLoop();
  }
}

function reviewStep(dir) {
  if (!state || cfg.mode === 'follow') return;
  const n = (state.move_history || []).length;
  if (dir < 0) {
    reviewPly = (reviewPly === null) ? Math.max(0, n - 1) : Math.max(0, reviewPly - 1);
  } else {
    if (reviewPly === null) return;
    reviewPly = reviewPly + 1;
    if (reviewPly >= n) reviewPly = null;
  }
  renderAll();
}

function toggleFullscreen() {
  try {
    if (document.fullscreenElement) document.exitFullscreen();
    else document.documentElement.requestFullscreen();
  } catch (e) { /* 部分宿主不允许全屏 */ }
}

function toggleMute() {
  const on = !(cfg.sound || cfg.voice);
  cfg.sound = on; cfg.voice = on;
  SoundFX.enabled = on;
  VoiceFX.enabled = on;
  const cs = document.getElementById('ck-sound'), cv = document.getElementById('ck-voice');
  if (cs) cs.checked = on;
  if (cv) cv.checked = on;
}

function applyLock() {
  document.body.classList.toggle('locked', !!cfg.lock);
}

document.addEventListener('keydown', (e) => {
  const t = e.target;
  if (t && (t.tagName === 'INPUT' || t.tagName === 'SELECT' || t.tagName === 'TEXTAREA')) return;
  const k = e.key;
  if (k === ' ') { e.preventDefault(); toggleAuto(); }
  else if (k === 'n' || k === 'N') { if (cfg.mode !== 'follow') newGame(); }
  else if (k === 'f' || k === 'F') toggleFullscreen();
  else if (k === 'm' || k === 'M') toggleMute();
  else if (k === 'ArrowLeft') { e.preventDefault(); reviewStep(-1); }
  else if (k === 'ArrowRight') { e.preventDefault(); reviewStep(1); }
  else if (k === 'Escape') {
    const ro = document.getElementById('report-overlay');
    if (ro && ro.classList.contains('show')) { ro.classList.remove('show'); return; }
    if (reviewPly !== null) { reviewPly = null; renderAll(); }
  }
  else if (k === 'h' || k === 'H') document.getElementById('console').classList.toggle('open');
});

/* ---- 战报卡片：1080×1440 分享图（结果/走势/关键好棋/终局盘面） ---- */
function drawMiniBoard(ctx, B, x, y, w) {
  const h = w * 10 / 9;
  const cw = w / 9, ch = h / 10;
  ctx.fillStyle = '#232a40';
  ctx.fillRect(x, y, w, h);
  ctx.strokeStyle = 'rgba(245,200,120,0.5)';
  ctx.lineWidth = 1.5;
  for (let i = 0; i < 10; i++) {
    ctx.beginPath();
    ctx.moveTo(x, y + i * ch + ch / 2);
    ctx.lineTo(x + w, y + i * ch + ch / 2);
    ctx.stroke();
  }
  for (let j = 0; j < 9; j++) {
    ctx.beginPath();
    ctx.moveTo(x + j * cw + cw / 2, y);
    ctx.lineTo(x + j * cw + cw / 2, y + h);
    ctx.stroke();
  }
  for (let r = 0; r < 10; r++) {
    for (let c = 0; c < 9; c++) {
      const p = B[r][c];
      if (!p || p === '.') continue;
      const cx = x + c * cw + cw / 2, cy = y + (9 - r) * ch + ch / 2;
      const rad = Math.min(cw, ch) * 0.42;
      const isRed = p === p.toUpperCase();
      ctx.fillStyle = isRed ? '#f6e3c8' : '#dfe5ec';
      ctx.beginPath(); ctx.arc(cx, cy, rad, 0, Math.PI * 2); ctx.fill();
      ctx.lineWidth = 2.5;
      ctx.strokeStyle = isRed ? '#b03a2e' : '#2f3b4c';
      ctx.stroke();
      ctx.fillStyle = isRed ? '#b03a2e' : '#2f3b4c';
      ctx.font = 'bold ' + Math.round(rad * 1.15) + 'px KaiTi, serif';
      ctx.textAlign = 'center'; ctx.textBaseline = 'middle';
      ctx.fillText(PIECE_SHOW[p] || '', cx, cy + 1);
    }
  }
  ctx.textBaseline = 'alphabetic';
}

function buildReportCard() {
  const cv = document.getElementById('report-canvas');
  const ctx = cv.getContext('2d');
  const W = 1080, H = 1440;
  const g = ctx.createLinearGradient(0, 0, 0, H);
  g.addColorStop(0, '#2a0d12'); g.addColorStop(1, '#15060b');
  ctx.fillStyle = g; ctx.fillRect(0, 0, W, H);
  ctx.strokeStyle = 'rgba(245,196,81,0.85)'; ctx.lineWidth = 6;
  ctx.strokeRect(18, 18, W - 36, H - 36);

  ctx.textAlign = 'center';
  ctx.fillStyle = '#f5c451';
  ctx.font = 'bold 56px "Microsoft YaHei", sans-serif';
  ctx.fillText(cfg.title || '象棋对局', W / 2, 116);
  ctx.fillStyle = '#d8b98a';
  ctx.font = '28px "Microsoft YaHei", sans-serif';
  const opening = detectOpening(notations);
  const subLine = [cfg.sub, opening, new Date().toLocaleDateString('zh-CN')].filter(Boolean).join(' · ');
  ctx.fillText(subLine, W / 2, 168);

  const whyMap = {
    checkmate: '将杀', resign: '认输', perpetual_check: '长将判负',
    mutual_check: '互长将判和', repetition: '三次重复', '60_moves': '自然限着',
    stalemate: '困毙', agreed_draw: '协商和棋', timeout: '超时判负',
  };
  const resText = state && state.winner === 'draw' ? '和 棋'
    : (state && state.winner === 'black' ? '黑方胜' : '红方胜');
  ctx.fillStyle = '#fff';
  ctx.font = 'bold 92px "Microsoft YaHei", sans-serif';
  ctx.fillText(resText, W / 2, 296);
  if (state && state.end_reason) {
    ctx.fillStyle = '#d8b98a'; ctx.font = '30px "Microsoft YaHei", sans-serif';
    ctx.fillText(whyMap[state.end_reason] || state.end_reason, W / 2, 348);
  }

  ctx.font = 'bold 44px "Microsoft YaHei", sans-serif';
  ctx.fillStyle = '#ff9d94'; ctx.textAlign = 'right';
  ctx.fillText(cfg.nameRed, W / 2 - 66, 438);
  ctx.fillStyle = '#f5c451'; ctx.textAlign = 'center';
  ctx.font = 'bold 34px "Microsoft YaHei", sans-serif';
  ctx.fillText('VS', W / 2, 436);
  ctx.fillStyle = '#9fc0f5'; ctx.textAlign = 'left';
  ctx.font = 'bold 44px "Microsoft YaHei", sans-serif';
  ctx.fillText(cfg.nameBlack, W / 2 + 66, 438);
  ctx.textAlign = 'center';

  const B = viewBoard();
  let matR = 0, matB = 0;
  for (let i = 0; i < 10; i++) {
    for (let j = 0; j < 9; j++) {
      const p = B[i][j];
      if (!p || p === '.') continue;
      const v = MAT_VAL[p.toUpperCase()] || 0;
      if (p === p.toUpperCase()) matR += v; else matB += v;
    }
  }
  const matD = matR - matB;
  ctx.fillStyle = '#d8b98a'; ctx.font = '26px Consolas, monospace';
  ctx.fillText('子力差 ' + (matD > 0 ? '+' : '') + (Math.round(matD * 10) / 10) +
    '（红方视角） · 共 ' + notations.length + ' 手', W / 2, 500);

  // 胜率曲线
  const px = 80, py = 556, pw = W - 160, ph = 296;
  ctx.fillStyle = 'rgba(255,255,255,0.05)';
  ctx.fillRect(px, py, pw, ph);
  ctx.strokeStyle = 'rgba(255,255,255,0.32)'; ctx.lineWidth = 2;
  ctx.beginPath(); ctx.moveTo(px, py + ph / 2); ctx.lineTo(px + pw, py + ph / 2); ctx.stroke();
  if (evalHistory.length >= 2) {
    ctx.beginPath();
    evalHistory.forEach((e, i) => {
      const x = px + (e.ply / Math.max(1, notations.length)) * pw;
      const y = py + ph / 2 - Math.tanh(e.score / SPREAD) * (ph / 2 - 12);
      if (i === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
    });
    ctx.strokeStyle = '#f5c451'; ctx.lineWidth = 4; ctx.stroke();
  } else {
    ctx.fillStyle = 'rgba(255,255,255,0.4)';
    ctx.font = '26px sans-serif';
    ctx.fillText('（本局无评估数据）', W / 2, py + ph / 2);
  }
  ctx.fillStyle = '#d8b98a'; ctx.font = '22px sans-serif';
  ctx.fillText('局势走势（红方视角）', W / 2, py - 14);

  // 关键好棋 Top3
  const keys = [];
  for (let i = 0; i < notations.length; i++) {
    const before = evalAt(i), after = evalAt(i + 1);
    if (before === undefined || after === undefined) continue;
    const moverRed = (i % 2 === 0);
    let gain = ((after - before) / 100) * (moverRed ? 1 : -1);
    gain = Math.max(-10, Math.min(10, gain));
    keys.push({ i, gain });
  }
  keys.sort((a, b) => Math.abs(b.gain) - Math.abs(a.gain));
  ctx.textAlign = 'left';
  ctx.fillStyle = '#f5c451'; ctx.font = 'bold 30px "Microsoft YaHei", sans-serif';
  ctx.fillText('关键好棋', px, 926);
  ctx.font = '28px "Microsoft YaHei", sans-serif';
  keys.slice(0, 3).forEach((k, idx) => {
    const q = moveQuality(k.i);
    const label = q === 'brilliant' ? '妙手' : q === 'good' ? '好棋'
      : q === 'mistake' ? '疑问手' : q === 'blunder' ? '败着' : '本手';
    const y = 976 + idx * 46;
    ctx.fillStyle = '#e8eaf0';
    ctx.fillText((Math.floor(k.i / 2) + 1) + (k.i % 2 === 0 ? '.红 ' : '.黑 ') + notations[k.i], px, y);
    ctx.fillStyle = k.gain > 0 ? '#6ee7a2' : '#ff8d80';
    ctx.fillText('（' + label + ' ' + (k.gain > 0 ? '+' : '') + k.gain.toFixed(1) + '）', px + 340, y);
  });

  // 终局盘面
  drawMiniBoard(ctx, B, W - 396, 902, 310);

  ctx.textAlign = 'center';
  ctx.fillStyle = 'rgba(216,185,138,0.8)';
  ctx.font = '24px "Microsoft YaHei", sans-serif';
  ctx.fillText('由象棋直播生成 · 2v2.ai', W / 2, H - 64);
}

function showReport() {
  buildReportCard();
  document.getElementById('report-overlay').classList.add('show');
}

function wireBatch2() {
  const $ = (id) => document.getElementById(id);
  $('btn-report').addEventListener('click', showReport);
  $('btn-mate-report').addEventListener('click', (e) => {
    e.stopPropagation();
    showReport();
  });
  $('btn-mate-close').addEventListener('click', (e) => {
    e.stopPropagation();
    document.getElementById('mate-overlay').classList.remove('show');
  });
  $('btn-report-dl').addEventListener('click', () => {
    const cv = document.getElementById('report-canvas');
    const a = document.createElement('a');
    a.download = 'chess-report-' + Date.now() + '.png';
    a.href = cv.toDataURL('image/png');
    a.click();
  });
  $('btn-report-close').addEventListener('click', () => {
    document.getElementById('report-overlay').classList.remove('show');
  });
  $('ck-lock').addEventListener('change', (e) => {
    cfg.lock = e.target.checked;
    applyLock();
  });
  $('ck-lock').checked = cfg.lock;
  applyLock();

  // AI 解说控制
  const cbBar = document.getElementById('commentary-bar');
  $('sel-commentary').addEventListener('change', (e) => {
    cfg.commentary = e.target.value !== 'off';
    if (cbBar) cbBar.classList.toggle('off', !cfg.commentary);
    if (cfg.commentary) requestCommentary('periodic', { manual: true });
  });
  $('sel-cstyle').addEventListener('change', (e) => { cfg.cstyle = e.target.value; });
  $('btn-commentary').addEventListener('click', () => requestCommentary('periodic', { manual: true }));
  $('sel-commentary').value = cfg.commentary ? 'on' : 'off';
  $('sel-cstyle').value = cfg.cstyle;
  if (cbBar) cbBar.classList.toggle('off', !cfg.commentary);

  // 观众互动
  $('sel-votesec').addEventListener('change', (e) => {
    cfg.voteSeconds = parseFloat(e.target.value) || 10;
  });
  $('btn-vote-link').addEventListener('click', () => {
    const dir = location.pathname.replace(/\/[^/]*$/, '');
    const q = new URLSearchParams({ room: cfg.room, title: cfg.title });
    const u = location.origin + dir + '/vote?' + q.toString();
    (navigator.clipboard ? navigator.clipboard.writeText(u) : Promise.reject())
      .then(() => {
        $('btn-vote-link').textContent = '已复制投票链接 ✓';
        setTimeout(() => { $('btn-vote-link').textContent = '复制观众投票链接'; }, 1600);
      })
      .catch(() => { window.prompt('把此链接发给观众：', u); });
  });
  const ctlBtn = (id, type) => {
    $(id).addEventListener('click', () => {
      const viewer = ($('in-viewer').value || '').trim() || '场控';
      const text = ($('in-control').value || '').trim() || '加油！';
      pushControl(type, viewer, text);
      if (type === 'comment') $('in-control').value = '';
    });
  };
  ctlBtn('btn-ctrl-comment', 'comment');
  ctlBtn('btn-ctrl-enter', 'enter');
  ctlBtn('btn-ctrl-gift', 'gift');
  $('btn-draw-accept').addEventListener('click', () => decideDraw('accept'));
  $('btn-draw-reject').addEventListener('click', () => decideDraw('reject'));
  $('btn-help').addEventListener('click', () => showHelpToast('新观众', true));
  $('btn-promo').addEventListener('click', () => sendPromoNow());
  $('sel-promo').addEventListener('change', (e) => {
    cfg.promoSec = parseInt(e.target.value, 10) || 0;
    lastPromoAt = Date.now();
  });
  $('sel-votesec').value = String(cfg.voteSeconds);
  $('sel-promo').value = String(cfg.promoSec);

  // 设置持久化：控件变化后统一保存；手动改动会解除该字段的 URL 锁定
  const SETTING_CONTROLS = {
    'sel-mode': ['mode'], 'sel-side': ['humanSide'], 'sel-think': ['thinkSec'],
    'sel-master': ['masterMode'], 'sel-pool': ['bookPool'],
    'sel-depth': ['depth'], 'sel-clock': ['clockMin'], 'sel-step': ['stepSec'],
    'sel-second': ['secondMin'], 'sel-minstep': ['minStepMs'],
    'sel-minstep-black': ['minStepBlackMs'],
    'in-title': ['title'], 'in-sub': ['sub'], 'in-red': ['nameRed'],
    'in-black': ['nameBlack'], 'in-room': ['room'],
    'sel-theme': ['theme'], 'sel-layout': ['layout'], 'sel-safe': ['safeBottom'],
    'sel-platform': ['platform', 'layout', 'safeBottom', 'voice', 'toast'],
    'ck-arrow': ['arrow'], 'ck-eval': ['evalOn'], 'ck-sound': ['sound'],
    'ck-voice': ['voice'], 'sel-tts': ['ttsEngine'], 'sel-tts-voice': ['ttsVoice'],
    'ck-toast': ['toast'], 'ck-flip': ['flip'],
    'ck-autonew': ['autoNew'], 'sel-commentary': ['commentary'],
    'sel-cstyle': ['cstyle'], 'sel-votesec': ['voteSeconds'], 'sel-promo': ['promoSec'],
  };
  const consoleEl = $('console');
  if (consoleEl) {
    ['change', 'input'].forEach(ev => consoleEl.addEventListener(ev, (e) => {
      const keys = SETTING_CONTROLS[e.target.id];
      if (keys) keys.forEach(k => urlPinned.delete(k));
      saveSettings();
    }));
  }
}

// ---------- 14c. AI 实时解说（/live/commentary → 本地 Qwen，失败回退模板） ----------
const COMMENTARY_GAP = 9000;        // 非热点事件的最小间隔
let lastCommentaryTs = 0;
let commentaryPly = -1;
let lastCommentaryText = '';

function renderCommentary(text, priority) {
  if (!text) return;
  lastCommentaryText = text;
  const el = document.getElementById('commentary-text');
  if (!el) return;
  el.textContent = text;
  el.classList.remove('fade-in');
  void el.offsetWidth;
  el.classList.add('fade-in');
  // 字幕永远立即更新；语音按优先级仲裁，不与其他声音重叠
  VoiceFX.speak(text, priority || 'social');
}

function buildCommentaryCtx(event) {
  const sc = currentEvalScore();
  return {
    style: cfg.cstyle,
    event: event,
    red: cfg.nameRed,
    black: cfg.nameBlack,
    opening: detectOpening(notations),
    move_no: notations.length,
    moves_cn: notations.slice(-8),
    last_move_cn: notations[notations.length - 1] || '',
    eval_pawns: (sc === null || sc === undefined) ? null : Math.round(sc / 100 * 10) / 10,
    winner: state ? state.winner : null,
    end_reason: state ? state.end_reason : null,
  };
}

// 服务器不可达时的本地模板兜底（与 commentary.py 的模板同风格）
const CB_LOCAL_TPL = {
  capture: ['吃子！短兵相接了。', '这一吃，局面更乱了。', '吃子！双方都不手软。'],
  check: ['将军！这一下来得突然。', '将军！得先应将了。', '将起来了，小心应对。'],
  brilliant: ['好棋！这一步走得漂亮！', '妙手！局面一下子打开了。', '漂亮！这一手有水平。'],
  blunder: ['哎呀，这步出问题了！', '失误了，局势要变天。', '这步漏了，代价不小。'],
  even: ['局面还很胶着。', '双方都在试探。', '对局还在僵持阶段。', '这一段走得很谨慎。'],
  red: ['红方现在握有主动。', '红方占优，看能不能稳住。', '红方的棋好下一些。'],
  black: ['黑方反先，红方压力不小。', '黑方局势不错，步步紧逼。', '黑方下得更积极。'],
};
function localCommentary(ctx) {
  if (ctx.event === 'mate') {
    return ctx.winner === 'red' ? '红方胜！恭喜红方！'
      : ctx.winner === 'black' ? '黑方胜！恭喜黑方！' : '和棋，双方握手言和。';
  }
  const t = CB_LOCAL_TPL[ctx.event];
  if (t) return t[Math.floor(Math.random() * t.length)];
  const ev = ctx.eval_pawns || 0;
  const k = ev >= 0.8 ? 'red' : (ev <= -0.8 ? 'black' : 'even');
  const arr = CB_LOCAL_TPL[k];
  return arr[Math.floor(Math.random() * arr.length)];
}

async function requestCommentary(event, opts2) {
  opts2 = opts2 || {};
  if (!cfg.commentary && !opts2.manual) return;
  const ply = (state && state.move_history || []).length;
  const hot = event === 'mate' || event === 'blunder' || event === 'brilliant';
  const now = Date.now();
  if (!opts2.manual) {
    if (hot) {
      if (now - lastCommentaryTs < 2500) return;      // 热点事件只做防抖
    } else {
      if (commentaryPly === ply || now - lastCommentaryTs < COMMENTARY_GAP) return;
    }
  }
  commentaryPly = ply;
  lastCommentaryTs = now;
  const ctx = buildCommentaryCtx(event);
  renderCommentary('……', 'commentary');
  try {
    const r = await fetch(LIVE_BASE + '/commentary', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(ctx),
    });
    const d = await r.json();
    if (d && d.text) {
      renderCommentary(d.text, 'commentary');
      schedulePush();
      return;
    }
  } catch (e) { /* 服务器不可达：本地模板兜底 */ }
  renderCommentary(localCommentary(ctx), 'commentary');
  schedulePush();
}

// ---------- 14d. 观众互动：三选一投票走棋 + 场控事件 ----------
let audienceRunning = false;
let lastControlTs = 0;

async function collectAllLegalMoves() {
  if (!state) return [];
  const cells = [];
  for (let r = 0; r < 10; r++) {
    for (let c = 0; c < 9; c++) {
      const p = state.board[r][c];
      if (!p || p === '.') continue;
      const isRed = p === p.toUpperCase();
      if ((state.current_player === 'red') === isRed) cells.push([r, c]);
    }
  }
  const results = await Promise.all(cells.map(rc =>
    api('legal_moves', { row: rc[0], col: rc[1] }).catch(() => ({ moves: [] }))));
  const out = [];
  results.forEach((d, i) => {
    (d.moves || []).forEach(m => out.push([cells[i][0], cells[i][1], m.to[0], m.to[1]]));
  });
  return out;
}

function pickCandidates(moves) {
  const key = (m) => m.join(',');
  const seen = new Set(), chosen = [];
  const add = (m) => {
    if (m && !seen.has(key(m)) && chosen.length < 3) {
      seen.add(key(m));
      chosen.push(m);
    }
  };
  const caps = moves.filter(m => {
    const p = state.board[m[2]] && state.board[m[2]][m[3]];
    return p && p !== '.';
  });
  // ① 引擎推荐 ② 一个吃子 ③ 走法列表中间的一条（避免总选边路）
  const best = evalInfo && evalInfo.bestmove;
  add(best && moves.find(m => key(m) === key(best)));
  add(caps[Math.floor(Math.random() * caps.length)]);
  const rest = moves.filter(m => !seen.has(key(m)));
  if (rest.length) add(rest[Math.floor(rest.length / 2)]);
  for (const m of moves) { if (chosen.length >= 3) break; add(m); }
  return chosen;
}

function renderVoteStrip(d) {
  const strip = document.getElementById('vote-strip');
  const box = document.getElementById('vote-options');
  if (!strip || !box) return;
  strip.classList.add('show');
  document.getElementById('vote-countdown').textContent =
    d.active ? (Math.ceil(d.remaining) + 's') : '结算中';
  const labels = d.labels || [];
  if (box.children.length !== labels.length) {
    box.innerHTML = '';
    labels.forEach((label, i) => {
      const el = document.createElement('div');
      el.className = 'vs-opt';
      el.innerHTML = '<span>' + (i + 1) + '. ' + label + '</span>' +
        '<span class="vcount">0 票</span><i class="vbar" style="width:0"></i>';
      box.appendChild(el);
    });
  }
  const max = Math.max(1, d.total || 0);
  labels.forEach((label, i) => {
    const el = box.children[i];
    if (!el) return;
    const cnt = (d.tally && d.tally[i]) || 0;
    el.querySelector('.vcount').textContent = cnt + ' 票';
    el.querySelector('.vbar').style.width = (cnt / max * 100) + '%';
    el.classList.toggle('lead', d.leader === i);
  });
}

const seenControlIds = new Set();   // 防止「立即渲染 + 轮询渲染」双播
function renderControlEvent(e) {
  if (!e || !e.id || seenControlIds.has(e.id)) return;
  seenControlIds.add(e.id);
  if (seenControlIds.size > 200) {
    const it = seenControlIds.values();
    for (let i = 0; i < 100; i++) seenControlIds.delete(it.next().value);
  }
  let text = '';
  if (e.type === 'comment') text = e.viewer + '：' + e.text;
  else if (e.type === 'enter') {
    text = '欢迎 ' + e.viewer + ' 进入直播间';
    showHelpToast(e.viewer);
  }
  else if (e.type === 'gift') text = '感谢 ' + e.viewer + ' 送出 ' + e.text;
  else text = (e.viewer ? e.viewer + '：' : '') + e.text;
  renderCommentary(text);   // 字幕条 + TTS 配音
  // 观众评论 → 统一投给状态机（服务端节流 + AI 答复统一裁决，无人介入）
  if (e.type === 'comment' && e.text) {
    fetch(LIVE_BASE + '/event', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ room: cfg.room, kind: 'comment',
        viewer: e.viewer, text: e.text }),
    }).catch(() => {});
  }
}

async function pushControl(type, viewer, text) {
  try {
    const r = await fetch(LIVE_BASE + '/control', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ room: cfg.room, type, viewer, text }),
    });
    const d = await r.json();
    if (d && d.event) renderControlEvent(d.event);
  } catch (e) { /* 服务器不可达：静默 */ }
}

async function controlTick() {
  try {
    const r = await fetch(LIVE_BASE + '/control?room=' + encodeURIComponent(cfg.room) +
      '&since=' + lastControlTs + '&_=' + Date.now());
    const d = await r.json();
    (d.events || []).forEach(e => {
      if (e.ts > lastControlTs) lastControlTs = e.ts;
      renderControlEvent(e);
    });
  } catch (e) { /* 静默重试 */ }
  setTimeout(controlTick, 1000);
}

async function refreshPending() {
  try {
    const r = await fetch(LIVE_BASE + '/vote_pending?room=' +
      encodeURIComponent(cfg.room) + '&_=' + Date.now());
    const d = await r.json();
    const box = document.getElementById('pending-list');
    if (!box) return;
    box.innerHTML = '';
    (d.items || []).slice(-8).reverse().forEach(item => {
      const row = document.createElement('div');
      row.className = 'pending-row';
      const info = document.createElement('div');
      info.className = 'pinfo';
      info.textContent = (item.fan ? '★ ' : '') + item.viewer + '：' + item.text;
      const small = document.createElement('small');
      small.textContent = '置信 ' + item.confidence + ' · ' + (item.reason || 'unparsed') +
        ' · 第' + item.seq + '轮';
      info.appendChild(small);
      row.appendChild(info);
      for (let i = 1; i <= 3; i++) {
        const b = document.createElement('button');
        b.textContent = String(i);
        b.title = '以此选项通过';
        b.addEventListener('click', async () => {
          await actPending(item.id, 'approve', i);
          refreshPending();
        });
        row.appendChild(b);
      }
      const x = document.createElement('button');
      x.textContent = '✕';
      x.title = '否决';
      x.addEventListener('click', async () => {
        await actPending(item.id, 'reject', 0);
        refreshPending();
      });
      row.appendChild(x);
      box.appendChild(row);
    });
  } catch (e) { /* 静默重试 */ }
}

async function actPending(id, action, pick) {
  try {
    await fetch(LIVE_BASE + '/vote_pending', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ room: cfg.room, id, action, pick }),
    });
  } catch (e) { /* 静默 */ }
}

async function pendingTick() {
  await refreshPending();
  setTimeout(pendingTick, 1500);
}

// ---- 全自动裁决器：消费服务端统一事件队列，无人值守执行 ----
let consumedAutoSeqs = [];
async function autoDirectorTick() {
  if (cfg.mode === 'follow') { setTimeout(autoDirectorTick, 1200); return; }
  try {
    const r = await fetch(LIVE_BASE + '/event?room=' + encodeURIComponent(cfg.room) +
      '&ack=' + consumedAutoSeqs.join(',') + '&_=' + Date.now());
    const d = await r.json();
    consumedAutoSeqs = [];
    (d.actions || []).forEach(a => {
      if (a.qseq) consumedAutoSeqs.push(a.qseq);  // 本次取到的精确序号
      executeAutoAction(a);
    });
  } catch (e) { /* 静默重试 */ }
  setTimeout(autoDirectorTick, 900);
}

const executedAutoSeqs = new Set();
function executeAutoAction(a) {
  if (!a || !a.kind) return;
  // 对局控制（认输/和棋/悔棋）只允许自动类模式；play 模式主播掌控对局，观众不能代替
  const CONTROL_KINDS = /^(resign|draw|takeback)_/;
  if (CONTROL_KINDS.test(a.kind) && cfg.mode === 'play') {
    if (a.kind.endsWith('_execute')) renderCommentary('主播对局中，观众互动不影响棋局');
    return;
  }
  if (a.qseq && executedAutoSeqs.has(a.qseq)) return;   // 兜底：同序号绝不重复执行
  if (a.qseq) {
    executedAutoSeqs.add(a.qseq);
    if (executedAutoSeqs.size > 200) {
      const it = executedAutoSeqs.values();
      for (let i = 0; i < 100; i++) executedAutoSeqs.delete(it.next().value);
    }
  }
  const k = a.kind;
  // 社交互动：统一字幕/特效/音效（节流已在服务端完成）
  if (k === 'team_join') {
    const t = a.text === 'red' ? '红方组' : '黑方组';
    renderCommentary(a.viewer + ' 加入了' + t + '！');
    SoundFX.play('move');
    starBurst('star');
  } else if (k === 'welcome') {
    showHelpToast(a.viewer);
    SoundFX.play('move');
  } else if (k === 'like') {
    renderCommentary('谢谢 ' + a.viewer + ' 点赞！');
    starBurst('like');
  } else if (k === 'follow') {
    renderCommentary('感谢 ' + a.viewer + ' 关注主播！');
    starBurst('star');
  } else if (k === 'rank') {
    renderCommentary('恭喜 ' + a.viewer + ' 登上榜一！');
    starBurst('gift');
  } else if (k === 'star') {
    renderCommentary('感谢 ' + a.viewer + ' 的小星星 ✨');
    starBurst('star');
  } else if (k === 'gift') {
    renderCommentary('感谢 ' + a.viewer + ' 送出 ' + (a.text || '礼物'));
    starBurst('gift');
  } else if (k === 'comment') {
    // 统一裁决后的 AI 答复（服务端已节流 3s）
    const sc = currentEvalScore();
    fetch(LIVE_BASE + '/reply', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ viewer: a.viewer, comment: a.text || '',
        opening: detectOpening(notations),
        eval_pawns: sc === null ? null : Math.round(sc / 100 * 10) / 10 }),
    }).then(r => r.json()).then(d => {
      if (d && d.text) renderCommentary('🎙 ' + d.text);
    }).catch(() => {});
  } else if (k === 'resign_pending') {
    renderCommentary((a.viewer || a.by || '观众') + ' 提议认输，还差一位观众附议');
  } else if (k === 'resign_execute') {
    // 多数票自动认输：服务端已校验提议者属于走子方阵营，这里认输方 = 当前走子方
    if (!state || state.game_over) return;
    const loser = state.current_player;
    api('resign', { player: loser }).then(d => {
      if (d && d.success) onState(d, { animate: false });
      renderCommentary('观众投票通过，' + (loser === 'red' ? '红方' : '黑方') + '认输');
    });
  } else if (k === 'draw_pending') {
    renderCommentary((a.viewer || a.by || '观众') + ' 提议和棋，还差一位观众附议');
  } else if (k === 'takeback_pending') {
    renderCommentary((a.viewer || a.by || '观众') + ' 提议悔棋，还差一位附议');
  } else if (k === 'takeback_execute') {
    if (!state || (state.move_history || []).length === 0) return;
    api('takeback', { count: 1 }).then(d => {
      if (d && d.success) onState(d, { animate: false });
      renderCommentary('观众投票通过，悔棋一手');
    });
  } else if (k === 'draw_execute') {
    // 多数票自动和棋：按局势裁决（劣势方提和且差距大则拒绝，否则接受）
    if (!state || state.game_over) return;
    const sc = currentEvalScore();
    const moverIsRed = (state.current_player === 'red');
    const moverAdv = (sc === null) ? 0 : (moverIsRed ? sc : -sc);  // 提和方大致=走子方
    if (moverAdv < -250) {
      renderCommentary('局势尚早，本局继续！');   // 提和方明显劣势 → 自动婉拒
    } else {
      finishAsDraw('观众投票通过 · 自动和棋');
    }
  }
}

let starBurstLast = 0;
function starBurst(kind) {
  const fx = document.getElementById('fx-canvas');
  if (!fx) return;
  const x = S.w / 2, y = S.h * 0.35;
  const n = kind === 'gift' ? 60 : (kind === 'star' ? 36 : 16);
  for (let i = 0; i < n; i++) {
    const a = Math.random() * Math.PI * 2, v = 2 + Math.random() * 6;
    particles.push({
      x: x, y: y, vx: Math.cos(a) * v, vy: Math.sin(a) * v - 3,
      life: 1, decay: 0.008 + Math.random() * 0.008,
      size: 4 + Math.random() * 6,
      color: kind === 'star' ? '#f5c451' : (kind === 'gift' ? '#ff8a7e' : '#9fc0f5'),
    });
  }
}

// ---- 观众提和：主播端轮询处理（保留人工兜底，自动裁决由 autoDirector 执行）----
let lastDrawSeq = 0;
async function drawRequestTick() {
  try {
    const r = await fetch(LIVE_BASE + '/draw?room=' + encodeURIComponent(cfg.room) +
      '&_=' + Date.now());
    const d = await r.json();
    const box = document.getElementById('draw-offer-box');
    if (box) {
      if (d.status === 'pending') {
        box.textContent = '⚑ ' + d.by + ' 提议和棋（第 ' + d.seq + ' 次）';
        box.classList.add('pending');
        if (d.seq !== lastDrawSeq) {
          lastDrawSeq = d.seq;
          renderCommentary('观众 ' + d.by + ' 提议和棋，请主播决定');
        }
      } else {
        box.textContent = d.status === 'accepted' ? '已接受和棋'
          : (d.status === 'rejected' ? '已婉拒 ' + d.by : '暂无提和');
        box.classList.remove('pending');
      }
    }
  } catch (e) { /* 静默重试 */ }
  setTimeout(drawRequestTick, 1200);
}

async function decideDraw(action) {
  try {
    const r = await fetch(LIVE_BASE + '/draw/decision', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ room: cfg.room, action, by: (document.getElementById('in-viewer')?.value || '').trim() || '主播' }),
    });
    const d = await r.json();
    if (!d || !d.ok) return;
    if (action === 'accept') {
      const who = (d.offer && d.offer.by) || '观众';
      finishAsDraw('应观众 ' + who + ' 提议和棋');
    } else {
      renderCommentary('主播婉拒了提和');
    }
    drawRequestTick();
  } catch (e) { /* 静默 */ }
}

async function runVoteRound(tk, teamMode) {
  const startedAt = Date.now();   // 投票轮开始=本步开始（含投票时长）
  const moves = await collectAllLegalMoves();
  if (!moves.length || !audienceRunning || tk !== gameToken) return false;
  const cands = pickCandidates(moves);
  const labels = cands.map(m => moveToCn(state.board, m));
  const side = teamMode ? state.current_player : null;
  const st = await fetch(LIVE_BASE + '/vote_round', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ room: cfg.room, candidates: cands, labels,
      duration: cfg.voteSeconds, side }),
  }).then(r => r.json()).catch(() => null);
  if (!st || !st.ok) { await sleep(1200); return true; }

  let final = null;
  // 看门狗：服务端重启会丢轮次（seq 归零），此时不能死等
  const hardDeadline = Date.now() + (cfg.voteSeconds + 15) * 1000;
  while (audienceRunning && tk === gameToken && state && !state.game_over
         && Date.now() < hardDeadline) {
    const d = await fetch(LIVE_BASE + '/vote?room=' + encodeURIComponent(cfg.room) +
      '&_=' + Date.now()).then(r => r.json()).catch(() => null);
    if (d && d.seq === st.seq) {
      renderVoteStrip(d);
      if (!d.active) { final = d; break; }
    }
    await sleep(500);
  }
  document.getElementById('vote-strip').classList.remove('show');
  if (!audienceRunning || tk !== gameToken || !state || state.game_over) return false;
  if (!final) {
    await sleep(1500);   // 轮次丢失/服务端重启：下一轮重新发起，不跳出循环
    return true;
  }

  const noVotes = !(final.total > 0);
  const pick = noVotes ? 0 : (final.leader >= 0 ? final.leader : 0);
  const label = (final.labels && final.labels[pick]) || labels[pick] || '';
  const mv = cands[pick];
  // 结果走场控通道（主播页 TTS 立即播，OBS 跟随端也能同步）
  const groupName = teamMode ? (side === 'red' ? '红方组' : '黑方组') : '观众';
  if (noVotes) {
    pushControl('system', '无人投票', '按引擎推荐 ' + label + ' 落子');
  } else {
    pushControl('system', groupName + '票选', label + ' 获胜');
  }
  const d2 = await api('move', {
    start_row: mv[0], start_col: mv[1], end_row: mv[2], end_col: mv[3],
  });
  if (d2 && d2.success) {
    await waitMinStep(startedAt, side || state.current_player);
    if (!audienceRunning || tk !== gameToken || !state || state.game_over) return false;
    onState(d2, { captured: d2.captured && d2.captured !== '.', useSearchScore: false });
    await sleep(400);
    // audience 模式：观众执一方、AI 执另一方；team 模式两边都是观众，无 AI
    if (!teamMode && !d2.game_over && d2.current_player !== cfg.humanSide) aiRespond();
  } else {
    await sleep(1200);   // 意外非法：避免空转刷屏
  }
  return true;
}

async function startAudienceLoop() {
  const tk = gameToken;
  while (audienceRunning && tk === gameToken && state && !state.game_over) {
    if (state.current_player !== cfg.humanSide) {
      await aiRespond();
      if (state && state.game_over) break;
      continue;
    }
    if (!await runVoteRound(tk)) break;
    if (state && state.game_over) break;
    await sleep(500);
  }
}

// 分组对弈：双方都靠观众组投票，无 AI 介入
async function startTeamLoop() {
  const tk = gameToken;
  while (audienceRunning && tk === gameToken && state && !state.game_over) {
    if (!await runVoteRound(tk, true)) break;
    if (state && state.game_over) break;
    await sleep(500);
  }
}

// ---------- 15. 启动 ----------
async function boot() {
  applyUiMode();
  applyTheme();
  applyPlatform();
  fitStage();
  initBoardSvg();
  buildBoardCells();
  applyNames();
  wireConsole();
  wireBatch2();
  startClockTicker();
  resetClocks();
  lastControlTs = Date.now() / 1000;   // 只播启动后的新场控事件
  controlTick();
  pendingTick();
  drawRequestTick();
  autoDirectorTick();
  startPromoTicker();

  if (cfg.mode === 'follow') {
    followTick();
    return;
  }

  setBoot(true, '引擎加载中…');
  // 恢复指定引擎（URL ?engine=）
  try {
    const d = await api('board');
    if (d) {
      onState(d, { animate: false, fromFollow: false, useSearchScore: false });
    }
    if (cfg.engine) {
      const sw = await api('switch_engine', { engine_id: cfg.engine });
      if (sw && sw.success) onState(sw, { animate: false, useSearchScore: false });
    }
    // 统一难度
    await liveSettings();
    setBoot(false);
  } catch (e) {
    console.error('boot', e);
    setBoot(true, '引擎未就绪（未运行 chess_server.py？）');
    return;
  }

  if (cfg.mode === 'auto') {
    if (!state || state.game_over) await newGame();
    autoRunning = true;
    setAutoUI(true);
    autoLoop();
  } else if (cfg.mode === 'audience') {
    if (!state || state.game_over) await newGame();
    audienceRunning = true;
    startAudienceLoop();
  } else if (cfg.mode === 'team') {
    if (!state || state.game_over) await newGame();
    audienceRunning = true;
    startTeamLoop();
  } else if (cfg.mode === 'play' && cfg.humanSide === 'black' && state && (state.move_history || []).length === 0) {
    aiRespond();
  }
  // 首帧即给出评估（直播打开就有「上帝视角」）
  if (cfg.evalOn && state && !state.game_over) requestEval();
}

window.__liveBoot = boot;
