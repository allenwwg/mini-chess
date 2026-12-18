/* 抖音小游戏 P0 入口：单机人机对弈 + 残局闯关。
 * 引擎在 Worker 里以 TTWebAssembly 运行；本文件负责 Canvas UI 与场景调度。 */
'use strict';

var U = require('./js/ui.js');
var BoardMod = require('./js/board.js');
var LEVELS = require('./js/levels.js');
var engine = require('./js/engine.js');

var sys = tt.getSystemInfoSync();
var W = sys.windowWidth;
var H = sys.windowHeight;
var DPR = sys.pixelRatio || 1;
var canvas = tt.createCanvas();
canvas.width = Math.floor(W * DPR);
canvas.height = Math.floor(H * DPR);
var ctx = canvas.getContext('2d');
ctx.scale(DPR, DPR);

// 布局：棋盘居中，上方标题栏，下方控制区
var boardCell = Math.min((W - 40) / 9, (H - 210) / 10);
var boardW = 8 * boardCell, boardH = 9 * boardCell;
var layout = {
  ox: (W - boardW) / 2,
  oy: 70 + (H - 70 - 150 - boardH) / 2,
  cell: boardCell,
};
var board = new BoardMod.Board(canvas, ctx, layout);

var app = {
  scene: 'menu',       // menu | play | levels
  difficulty: 3,       // 1 简单 2 普通 3 困难
  thinking: false,
  status: '正在加载引擎…',
  modal: null,
  progress: 0,
  playMode: 'free',    // free | level
  levelIdx: 0,
  lastResult: null,
};

var DIFFS = {
  1: { label: '简单', depth: 4, think: 0.4 },
  2: { label: '普通', depth: 6, think: 1.0 },
  3: { label: '困难', depth: 8, think: 2.0 },
};

// ---------- 引擎事件 ----------
engine.setErrorHandler(function (msg) {
  app.status = '引擎错误：' + msg;
  app.modal = {
    title: '加载失败',
    lines: [String(msg).slice(0, 40), '请确认基础库版本 ≥ 3.7.0'],
    buttons: [{ label: '知道了', primary: true, action: function () {} }],
  };
});

// ---------- 场景切换 ----------
function goMenu() {
  app.scene = 'menu';
  app.modal = null;
}
function goPlay(mode, levelIdx) {
  app.playMode = mode || 'free';
  app.levelIdx = levelIdx || 0;
  app.scene = 'play';
  app.thinking = false;
  app.lastResult = null;
  app.status = '准备中…';
  app.modal = null;
  board.setSelection(null, []);
  engine.call('settings', DIFFS[app.difficulty]).catch(function () {});
  var setup = (mode === 'level')
    ? engine.call('load', { moves: LEVELS[app.levelIdx].moves })
    : engine.call('reset', {});
  setup.then(function (st) {
    board.setPosition(st.board, st.last_move);
    app.status = (mode === 'level')
      ? ('第 ' + (app.levelIdx + 1) + ' 关 · ' + LEVELS[app.levelIdx].name + ' · 红方先行')
      : '人机对弈 · 您执红方先行';
  }).catch(function (e) { app.status = '初始化失败：' + e.message; });
}
function goLevels() {
  app.scene = 'levels';
  app.modal = null;
}

// ---------- 对弈逻辑 ----------
function onBoardTap(rc) {
  if (app.thinking || app.modal) return;
  engine.call('state').then(function (st) {
    if (st.game_over) { showResult(st); return; }
    var side = st.current_player;
    if (side !== 'red') { app.status = '等待对方走棋…'; return; }
    var piece = st.board[rc[0]][rc[1]];

    if (board.selected) {
      var sel = board.selected;
      var hitTarget = board.legalTargets.some(function (t) {
        return t[0] === rc[0] && t[1] === rc[1];
      });
      if (hitTarget) {
        doPlayerMove(sel[0], sel[1], rc[0], rc[1]);
        return;
      }
    }
    // 选中己方棋子 -> 查合法着法
    if (piece !== '.' && piece === piece.toUpperCase()) {
      engine.call('legal', { row: rc[0], col: rc[1] }).then(function (d) {
        var targets = (d.moves || []).map(function (m) { return m.to; });
        board.setSelection(rc, targets);
        app.status = '已选中 ' + pieceLabel(piece) + '，点击蓝色落点';
      });
    } else {
      board.setSelection(null, []);
      app.status = '请点击您的红色棋子';
    }
  });
}

function pieceLabel(p) {
  var m = { K: '帅', A: '仕', B: '相', R: '车', H: '马', C: '炮', P: '兵' };
  return m[p] || p;
}

function doPlayerMove(sr, sc, er, ec) {
  app.thinking = true;
  board.setSelection(null, []);
  engine.call('move', { sr: sr, sc: sc, er: er, ec: ec }).then(function (st) {
    if (!st.success) { app.thinking = false; app.status = '非法着法'; return; }
    board.setPosition(st.board, st.last_move);
    if (st.game_over) { app.thinking = false; showResult(st); return; }
    app.status = '对方思考中…';
    return engine.call('ai').then(function (aiSt) {
      app.thinking = false;
      if (!aiSt.success) { app.status = '对方无棋可走'; showResult(aiSt); return; }
      board.setPosition(aiSt.board, aiSt.last_move);
      if (aiSt.game_over) { showResult(aiSt); return; }
      app.status = '轮到您走棋';
    });
  }).catch(function (e) {
    app.thinking = false;
    app.status = '着法失败：' + e.message;
  });
}

function showResult(st) {
  var win = st.winner === 'red';
  var title = win ? '闯关成功！' : (st.winner === 'black' ? '挑战失败' : '和棋');
  var lines = [reasonText(st.end_reason)];
  var btns = [
    { label: '再来一局', primary: true, action: function () { goPlay(app.playMode, app.levelIdx); } },
    { label: app.playMode === 'level' ? '关卡列表' : '返回菜单', action: function () {
        goPlay(app.playMode, app.levelIdx); // 占位，下面按钮会覆盖
      } },
  ];
  if (app.playMode === 'level') {
    btns[1].label = '关卡列表';
    btns[1].action = goLevels;
  } else {
    btns[1].label = '返回菜单';
    btns[1].action = goMenu;
  }
  // 闯关胜利：解锁下一关（存本地）
  if (win && app.playMode === 'level') {
    var unlocked = getUnlocked();
    if (app.levelIdx + 1 >= unlocked) setUnlocked(Math.min(LEVELS.length, app.levelIdx + 2));
  }
  app.modal = { title: title, lines: lines, buttons: btns };
}

function reasonText(reason) {
  var m = {
    checkmate: '将死对方，胜！', resign: '对方认输',
    perpetual_check: '长将判负', mutual_check: '双方长将，和棋',
    repetition: '重复局面，和棋', '60_moves': '60 回合限制，和棋',
    stalemate: '困毙',
  };
  return m[reason] || '对局结束';
}

// ---------- 本地存档 ----------
function getUnlocked() {
  try {
    var v = tt.getStorageSync('unlocked_levels');
    return v ? Number(v) : 1;
  } catch (e) { return 1; }
}
function setUnlocked(n) {
  try { tt.setStorageSync('unlocked_levels', String(n)); } catch (e) {}
}

// ---------- 提示 / 悔棋 ----------
function doHint() {
  if (app.thinking) return;
  app.status = '正在计算提示…';
  engine.call('hint', { think_ms: DIFFS[app.difficulty].think * 1000 }).then(function (d) {
    if (d.success && d.bestmove) {
      board.setHint(d.bestmove);
      app.status = '提示：绿色箭头为推荐着法';
    } else {
      app.status = '暂无提示（对局可能已结束）';
    }
  }).catch(function (e) { app.status = '提示失败：' + e.message; });
}
function doUndo() {
  if (app.thinking) return;
  engine.call('undo', { count: 2 }).then(function (st) {
    board.setPosition(st.board, st.last_move);
    app.status = '已悔棋，轮到您走';
  }).catch(function (e) { app.status = '悔棋失败：' + e.message; });
}

// ---------- 广告位（个人主体流量主），预留接口 ----------
var rewardedAd = null;
function showRewardedAd(onReward) {
  try {
    if (!rewardedAd) {
      rewardedAd = tt.createRewardedVideoAd({ adUnitId: 'YOUR_REWARDED_AD_UNIT_ID' });
      rewardedAd.onClose(function (res) {
        if (res && (res.isEnded || res.end)) onReward && onReward();
      });
    }
    rewardedAd.show().catch(function () {
      rewardedAd.load().then(function () { return rewardedAd.show(); }).catch(function () {});
    });
  } catch (e) {
    // 未开通流量主时静默跳过，不让广告阻断游戏
    onReward && onReward();
  }
}

// ---------- 渲染 ----------
function render() {
  U.fillBG(ctx, W, H);
  if (app.scene === 'menu') renderMenu();
  else if (app.scene === 'play') renderPlay();
  else if (app.scene === 'levels') renderLevels();

  if (app.modal) renderModal();
  requestAnimationFrame(render);
}

function renderHeader(title) {
  U.text(ctx, title, 16, 32, 20, U.COLORS.accent, 'left', true);
  // 右上角引擎状态灯
  ctx.fillStyle = engine.isReady() ? '#2e7d32' : '#c62828';
  ctx.beginPath();
  ctx.arc(W - 26, 30, 6, 0, Math.PI * 2);
  ctx.fill();
  U.text(ctx, engine.isReady() ? '引擎就绪' : '加载中', W - 40, 30, 12, U.COLORS.sub, 'right');
}

function renderMenu() {
  renderHeader('中国象棋');
  var cx = W / 2;
  var top = 90;
  U.text(ctx, '楚汉争雄', cx, top + 10, 30, U.COLORS.text, 'center', true);
  U.text(ctx, '单机对弈 · 残局闯关', cx, top + 48, 15, U.COLORS.sub, 'center');

  menuButtons = [
    { x: cx - 130, y: top + 100, w: 260, h: 54, label: '人机对弈', primary: true,
      action: function () { goPlay('free', 0); } },
    { x: cx - 130, y: top + 166, w: 260, h: 54, label: '残局闯关',
      action: goLevels },
  ];
  menuButtons.forEach(function (b) { U.button(ctx, b); });

  // 难度选择
  U.text(ctx, '难度', cx - 130, top + 254, 14, U.COLORS.sub, 'left');
  diffButtons = [];
  [1, 2, 3].forEach(function (d, i) {
    var b = { x: cx - 70 + i * 72, y: top + 232, w: 66, h: 40,
      label: DIFFS[d].label, color: app.difficulty === d ? U.COLORS.accent2 : U.COLORS.panel2,
      primary: app.difficulty === d, action: function () { app.difficulty = d; } };
    diffButtons.push(b);
    U.button(ctx, b);
  });
  U.text(ctx, '本地引擎 · 无需联网 · 个人主体广告变现预留', cx, H - 40, 12, U.COLORS.sub, 'center');
}

function renderPlay() {
  renderHeader(app.playMode === 'level' ? '残局闯关' : '人机对弈');
  board.draw();
  var bottomY = layout.oy + boardH + 18;
  U.text(ctx, app.status, W / 2, bottomY, 14, U.COLORS.sub, 'center');

  var by = bottomY + 24;
  playButtons = [
    { x: 12, y: by, w: (W - 48) / 3, h: 44, label: '悔棋', action: doUndo,
      disabled: app.thinking },
    { x: 20 + (W - 48) / 3, y: by, w: (W - 48) / 3, h: 44, label: '提示', action: doHint,
      disabled: app.thinking },
    { x: 28 + 2 * (W - 48) / 3, y: by, w: (W - 48) / 3, h: 44,
      label: app.playMode === 'level' ? '重开' : '新局',
      action: function () { goPlay(app.playMode, app.levelIdx); } },
  ];
  playButtons.forEach(function (b) { U.button(ctx, b); });
  backBtn = { x: 12, y: by + 54, w: 90, h: 36, label: '返回', action:
    app.playMode === 'level' ? goLevels : goMenu };
  U.button(ctx, backBtn);
}

function renderLevels() {
  renderHeader('残局闯关');
  var unlocked = getUnlocked();
  U.text(ctx, '已解锁 ' + unlocked + ' / ' + LEVELS.length + ' 关', W / 2, 82, 14, U.COLORS.sub, 'center');
  var cols = 3, cellW = (W - 32) / cols, cellH = 62;
  levelButtons = [];
  for (var i = 0; i < LEVELS.length; i++) {
    var r = Math.floor(i / cols), c = i % cols;
    var lv = LEVELS[i];
    var locked = (i + 1) > unlocked;
    var b = {
      x: 16 + c * cellW, y: 108 + r * (cellH + 8), w: cellW - 8, h: cellH,
      label: (locked ? '🔒 ' : '') + (i + 1) + '. ' + lv.name,
      fontSize: 13, disabled: locked,
      color: locked ? '#37414e' : (i < unlocked - 1 ? U.COLORS.accent2 : U.COLORS.panel2),
      action: function () { showLevelIntro(this._idx); },
    };
    b._idx = i;
    levelButtons.push(b);
    U.button(ctx, b);
  }
  backBtn = { x: 12, y: H - 50, w: 90, h: 36, label: '返回', action: goMenu };
  U.button(ctx, backBtn);
}

function showLevelIntro(idx) {
  var lv = LEVELS[idx];
  app.modal = {
    title: '第 ' + (idx + 1) + ' 关 · ' + lv.name,
    lines: [lv.desc, lv.hint, '红方先行，将死黑方获胜'],
    buttons: [
      { label: '开始挑战', primary: true, action: function () { goPlay('level', idx); } },
      { label: '取消', action: function () { app.modal = null; } },
    ],
  };
}

function renderModal() {
  var m = app.modal;
  var btns = U.modal(ctx, W, H, m.title, m.lines, m.buttons);
  modalButtons = btns;
  // 保存 action 到按钮对象
  for (var i = 0; i < btns.length; i++) btns[i].action = m.buttons[i].action;
}

// ---------- 触摸分发 ----------
var menuButtons = [], diffButtons = [], playButtons = [], levelButtons = [], backBtn = null, modalButtons = [];

tt.onTouchStart(function (e) {
  var t = (e.changedTouches && e.changedTouches[0]) || (e.touches && e.touches[0]);
  if (!t) return;
  var x = t.clientX, y = t.clientY;

  if (app.modal) {
    for (var i = 0; i < modalButtons.length; i++) {
      if (U.hitButton(modalButtons[i], x, y)) {
        var act = modalButtons[i].action;
        app.modal = null;
        if (act) act();
        return;
      }
    }
    return;
  }

  if (app.scene === 'menu') {
    var all = menuButtons.concat(diffButtons);
    for (var j = 0; j < all.length; j++) {
      if (U.hitButton(all[j], x, y)) { all[j].action(); return; }
    }
  } else if (app.scene === 'levels') {
    for (var k = 0; k < levelButtons.length; k++) {
      if (U.hitButton(levelButtons[k], x, y)) { levelButtons[k].action(); return; }
    }
    if (backBtn && U.hitButton(backBtn, x, y)) { backBtn.action(); return; }
  } else if (app.scene === 'play') {
    var pbs = playButtons.concat(backBtn ? [backBtn] : []);
    for (var m = 0; m < pbs.length; m++) {
      if (U.hitButton(pbs[m], x, y)) { pbs[m].action(); return; }
    }
    var rc = board.hit(x, y);
    if (rc) onBoardTap(rc);
  }
});

// ---------- 启动 ----------
engine.whenReady().then(function () {
  app.status = '引擎就绪';
  goMenu();
}).catch(function () {});

render();

// 预览版调试钩子：仅在浏览器环境暴露，抖音小游戏环境无 window 故不生效
if (typeof window !== 'undefined') {
  window.__chess = { app: app, board: board, layout: layout, engine: engine, W: W, H: H };
}
