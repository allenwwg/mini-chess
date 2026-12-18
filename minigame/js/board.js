/* Canvas 2D 棋盘渲染 + 触摸命中。引擎坐标系：行 0=红方底线，行 9=黑方底线。
 * 默认 flipped=true 使红方显示在屏幕下方（符合红先习惯）。 */
'use strict';

var PIECE_LABEL = {
  K: '帅', A: '仕', B: '相', R: '车', H: '马', C: '炮', P: '兵',
  k: '将', a: '士', b: '象', r: '车', h: '马', c: '炮', p: '卒',
};
var RED_COLOR = '#c62828';
var BLACK_COLOR = '#1b1b1b';

function isRedPiece(p) { return p && p === p.toUpperCase() && p !== '.'; }

function Board(canvas, ctx, layout) {
  this.canvas = canvas;
  this.ctx = ctx;
  this.layout = layout; // {ox, oy, cell}
  this.board = null;
  this.selected = null;      // [row, col]
  this.legalTargets = [];    // [[row, col], ...]
  this.lastMove = null;      // [sr, sc, er, ec]
  this.hintMove = null;      // [sr, sc, er, ec]
  this.flipped = true;       // true=红方在下(row0在屏幕底部); false=红方在上
}

Board.prototype.setPosition = function (board, lastMove) {
  this.board = board;
  this.lastMove = lastMove || null;
  this.selected = null;
  this.legalTargets = [];
  this.hintMove = null;
};

Board.prototype.setSelection = function (rc, targets) {
  this.selected = rc;
  this.legalTargets = targets || [];
};

Board.prototype.setHint = function (mv) { this.hintMove = mv || null; };

/* 逻辑行/列 -> 屏幕坐标（考虑翻面） */
Board.prototype.cellXY = function (row, col) {
  var L = this.layout;
  var r = this.flipped ? 9 - row : row;
  var c = this.flipped ? 8 - col : col;
  return { x: L.ox + c * L.cell, y: L.oy + r * L.cell };
};

/* 屏幕坐标 -> 逻辑行/列，命中棋盘则返回 [row,col]，否则 null */
Board.prototype.hit = function (x, y) {
  var L = this.layout;
  var c = Math.round((x - L.ox) / L.cell);
  var r = Math.round((y - L.oy) / L.cell);
  if (r < 0 || r > 9 || c < 0 || c > 8) return null;
  if (Math.abs(x - (L.ox + c * L.cell)) > L.cell * 0.55) return null;
  if (Math.abs(y - (L.oy + r * L.cell)) > L.cell * 0.55) return null;
  var lr = this.flipped ? 9 - r : r;
  var lc = this.flipped ? 8 - c : c;
  return [lr, lc];
};

Board.prototype.draw = function () {
  var ctx = this.ctx;
  var L = this.layout;
  var cell = L.cell;
  var ox = L.ox, oy = L.oy;
  var W = 8 * cell, H = 9 * cell;
  var pad = cell * 0.5;

  ctx.save();
  // 木纹底色
  ctx.fillStyle = '#f0d9a8';
  ctx.fillRect(ox - pad, oy - pad, W + 2 * pad, H + 2 * pad);
  ctx.strokeStyle = '#8b5a2b';
  ctx.lineWidth = 2;
  ctx.strokeRect(ox - pad, oy - pad, W + 2 * pad, H + 2 * pad);

  // 横线（10 条）
  ctx.strokeStyle = '#5b3a1a';
  ctx.lineWidth = 1;
  for (var r = 0; r < 10; r++) {
    ctx.beginPath();
    ctx.moveTo(ox, oy + r * cell);
    ctx.lineTo(ox + W, oy + r * cell);
    ctx.stroke();
  }
  // 竖线：上下两端连到边，中间断开（楚河汉界）
  for (var c = 0; c < 9; c++) {
    var x = ox + c * cell;
    if (c === 0 || c === 8) {
      ctx.beginPath(); ctx.moveTo(x, oy); ctx.lineTo(x, oy + H); ctx.stroke();
    } else {
      ctx.beginPath(); ctx.moveTo(x, oy); ctx.lineTo(x, oy + 4 * cell); ctx.stroke();
      ctx.beginPath(); ctx.moveTo(x, oy + 5 * cell); ctx.lineTo(x, oy + H); ctx.stroke();
    }
  }
  // 九宫斜线
  this._diag(0, 3, 2, 5);
  this._diag(2, 3, 0, 5);
  this._diag(7, 3, 9, 5);
  this._diag(9, 3, 7, 5);
  // 楚河汉界文字
  ctx.fillStyle = '#5b3a1a';
  ctx.font = Math.floor(cell * 0.42) + 'px serif';
  ctx.textAlign = 'center';
  ctx.textBaseline = 'middle';
  ctx.fillText('楚 河', ox + 2 * cell, oy + 4.5 * cell);
  ctx.fillText('汉 界', ox + 6 * cell, oy + 4.5 * cell);

  // 炮位/兵位星点
  this._stars();

  // 上一回合着法标记（起终点方框）
  if (this.lastMove) {
    this._mark(this.lastMove[0], this.lastMove[1], '#ffb300', 'stroke');
    this._mark(this.lastMove[2], this.lastMove[3], '#ffb300', 'stroke');
  }
  // 提示着法（绿色箭头）
  if (this.hintMove) {
    this._mark(this.hintMove[0], this.hintMove[1], '#2e7d32', 'stroke');
    this._arrow(this.hintMove[0], this.hintMove[1], this.hintMove[2], this.hintMove[3]);
  }
  // 选中高亮 + 可走点
  if (this.selected) {
    var p = this.cellXY(this.selected[0], this.selected[1]);
    ctx.beginPath();
    ctx.arc(p.x, p.y, cell * 0.52, 0, Math.PI * 2);
    ctx.fillStyle = 'rgba(46,125,50,0.28)';
    ctx.fill();
    ctx.strokeStyle = '#2e7d32';
    ctx.lineWidth = 2;
    ctx.stroke();
    for (var i = 0; i < this.legalTargets.length; i++) {
      var t = this.cellXY(this.legalTargets[i][0], this.legalTargets[i][1]);
      ctx.beginPath();
      ctx.arc(t.x, t.y, cell * 0.16, 0, Math.PI * 2);
      ctx.fillStyle = 'rgba(21,101,192,0.72)';
      ctx.fill();
    }
  }

  // 棋子
  if (this.board) {
    for (var rr = 0; rr < 10; rr++) {
      for (var cc = 0; cc < 9; cc++) {
        var piece = this.board[rr][cc];
        if (piece !== '.') this._piece(piece, rr, cc, cell);
      }
    }
  }
  ctx.restore();
};

Board.prototype._diag = function (r1, c1, r2, c2) {
  var ctx = this.ctx, L = this.layout;
  var p1 = this.cellXY(r1, c1), p2 = this.cellXY(r2, c2);
  ctx.beginPath();
  ctx.moveTo(p1.x, p1.y);
  ctx.lineTo(p2.x, p2.y);
  ctx.stroke();
};

Board.prototype._stars = function () {
  var ctx = this.ctx, L = this.layout, cell = L.cell;
  var pos = [[2, 1], [2, 7], [3, 0], [3, 2], [3, 4], [3, 6], [3, 8],
             [7, 1], [7, 7], [6, 0], [6, 2], [6, 4], [6, 6], [6, 8]];
  ctx.fillStyle = '#5b3a1a';
  var marks = [];
  pos.forEach(function (rc) { marks.push(this.cellXY(rc[0], rc[1])); }, this);
  // 炮位与兵位加角标（简化为小十字）
  var starPos = [[2, 1], [2, 7], [7, 1], [7, 7]];
  starPos.forEach(function (rc) {
    var p = this.cellXY(rc[0], rc[1]);
    var s = cell * 0.10;
    ctx.lineWidth = 1.5;
    ctx.beginPath();
    ctx.moveTo(p.x - s, p.y - s); ctx.lineTo(p.x + s, p.y - s);
    ctx.moveTo(p.x - s, p.y + s); ctx.lineTo(p.x + s, p.y + s);
    ctx.moveTo(p.x - s, p.y - s); ctx.lineTo(p.x - s, p.y + s);
    ctx.moveTo(p.x + s, p.y - s); ctx.lineTo(p.x + s, p.y + s);
    ctx.stroke();
  }, this);
};

Board.prototype._mark = function (row, col, color, mode) {
  var ctx = this.ctx, cell = this.layout.cell;
  var p = this.cellXY(row, col);
  var s = cell * 0.48;
  ctx.strokeStyle = color;
  ctx.lineWidth = 2;
  if (mode === 'stroke') ctx.strokeRect(p.x - s, p.y - s, 2 * s, 2 * s);
};

Board.prototype._arrow = function (sr, sc, er, ec) {
  var ctx = this.ctx;
  var a = this.cellXY(sr, sc), b = this.cellXY(er, ec);
  var ang = Math.atan2(b.y - a.y, b.x - a.x);
  var r = this.layout.cell * 0.32;
  var x1 = a.x + Math.cos(ang) * r, y1 = a.y + Math.sin(ang) * r;
  var x2 = b.x - Math.cos(ang) * r, y2 = b.y - Math.sin(ang) * r;
  ctx.strokeStyle = '#2e7d32';
  ctx.fillStyle = '#2e7d32';
  ctx.lineWidth = 3;
  ctx.beginPath(); ctx.moveTo(x1, y1); ctx.lineTo(x2, y2); ctx.stroke();
  ctx.beginPath();
  ctx.moveTo(x2, y2);
  ctx.lineTo(x2 - Math.cos(ang - 0.5) * 10, y2 - Math.sin(ang - 0.5) * 10);
  ctx.lineTo(x2 - Math.cos(ang + 0.5) * 10, y2 - Math.sin(ang + 0.5) * 10);
  ctx.closePath(); ctx.fill();
};

Board.prototype._piece = function (piece, row, col, cell) {
  var ctx = this.ctx;
  var p = this.cellXY(row, col);
  var radius = cell * 0.44;
  ctx.beginPath();
  ctx.arc(p.x, p.y, radius, 0, Math.PI * 2);
  ctx.fillStyle = '#fff8e7';
  ctx.fill();
  ctx.strokeStyle = '#5b3a1a';
  ctx.lineWidth = 2;
  ctx.stroke();
  ctx.beginPath();
  ctx.arc(p.x, p.y, radius * 0.86, 0, Math.PI * 2);
  ctx.strokeStyle = isRedPiece(piece) ? RED_COLOR : BLACK_COLOR;
  ctx.lineWidth = 1.2;
  ctx.stroke();
  ctx.fillStyle = isRedPiece(piece) ? RED_COLOR : BLACK_COLOR;
  ctx.font = 'bold ' + Math.floor(radius * 1.15) + 'px "Microsoft YaHei", sans-serif';
  ctx.textAlign = 'center';
  ctx.textBaseline = 'middle';
  var label = PIECE_LABEL[piece] || piece;
  // 红方在下不翻转文字（中文棋子正立即可读）
  ctx.fillText(label, p.x, p.y + 1);
};

module.exports = { Board: Board };
