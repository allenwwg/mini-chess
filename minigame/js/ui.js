/* 轻量 Canvas UI：按钮绘制与命中、文本工具、简单场景切换。 */
'use strict';
var U = {};

U.COLORS = {
  bg: '#101418',
  panel: '#1c2530',
  panel2: '#243040',
  accent: '#ffb300',
  accent2: '#2e7d32',
  text: '#eef2f7',
  sub: '#9fb0c3',
  danger: '#c62828',
};

U.fillBG = function (ctx, w, h) {
  ctx.fillStyle = U.COLORS.bg;
  ctx.fillRect(0, 0, w, h);
};

U.text = function (ctx, str, x, y, size, color, align, bold) {
  ctx.fillStyle = color || U.COLORS.text;
  ctx.font = (bold ? 'bold ' : '') + size + 'px "Microsoft YaHei", sans-serif';
  ctx.textAlign = align || 'left';
  ctx.textBaseline = 'middle';
  ctx.fillText(str, x, y);
};

U.button = function (ctx, btn) {
  var x = btn.x, y = btn.y, w = btn.w, h = btn.h;
  ctx.fillStyle = btn.disabled ? '#37414e' : (btn.color || U.COLORS.panel2);
  U.roundRect(ctx, x, y, w, h, 10);
  ctx.fill();
  ctx.strokeStyle = btn.border || (btn.disabled ? '#4a5563' : U.COLORS.accent);
  ctx.lineWidth = btn.primary ? 2 : 1;
  ctx.stroke();
  U.text(ctx, btn.label, x + w / 2, y + h / 2, btn.fontSize || 18,
    btn.disabled ? '#7c8794' : U.COLORS.text, 'center', !!btn.primary);
};

U.roundRect = function (ctx, x, y, w, h, r) {
  r = Math.min(r, h / 2, w / 2);
  ctx.beginPath();
  ctx.moveTo(x + r, y);
  ctx.arcTo(x + w, y, x + w, y + h, r);
  ctx.arcTo(x + w, y + h, x, y + h, r);
  ctx.arcTo(x, y + h, x, y, r);
  ctx.arcTo(x, y, x + w, y, r);
  ctx.closePath();
};

U.hitButton = function (btn, x, y) {
  return !btn.disabled && x >= btn.x && x <= btn.x + btn.w &&
    y >= btn.y && y <= btn.y + btn.h;
};

U.modal = function (ctx, w, h, title, lines, buttons) {
  ctx.fillStyle = 'rgba(0,0,0,0.6)';
  ctx.fillRect(0, 0, w, h);
  var mw = Math.min(w - 40, 360);
  var mh = 120 + lines.length * 26 + buttons.length * 0;
  var mx = (w - mw) / 2, my = (h - mh) / 2;
  ctx.fillStyle = U.COLORS.panel;
  U.roundRect(ctx, mx, my, mw, mh, 14);
  ctx.fill();
  ctx.strokeStyle = U.COLORS.accent;
  ctx.lineWidth = 2;
  ctx.stroke();
  U.text(ctx, title, mx + mw / 2, my + 30, 22, U.COLORS.accent, 'center', true);
  for (var i = 0; i < lines.length; i++) {
    U.text(ctx, lines[i], mx + mw / 2, my + 66 + i * 26, 14, U.COLORS.text, 'center');
  }
  return buttons.map(function (b, i) {
    var bw = (mw - 36) / buttons.length;
    return {
      x: mx + 18 + i * (bw + 8), y: my + mh - 54,
      w: bw, h: 40, label: b.label, color: b.color, primary: b.primary,
      action: b.action,
    };
  });
};

module.exports = U;
