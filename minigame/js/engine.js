/* 主线程侧的 Worker RPC 封装：把 postMessage 变成 Promise 调用。 */
'use strict';

var worker = tt.createWorker('workers/chess.js');
var seq = 1;
var pending = {};
var ready = false;
var readyWaiters = [];
var onError = null;

worker.onMessage = function (ev) {
  var msg = ev.data || {};
  if (msg.ready) {
    ready = true;
    readyWaiters.splice(0).forEach(function (fn) { fn(); });
    return;
  }
  var p = pending[msg.id];
  if (!p) return;
  delete pending[msg.id];
  if (msg.ok) p.resolve(msg.data);
  else p.reject(new Error(msg.error || 'worker error'));
};

worker.onError = function (err) {
  var text = (err && err.errMsg) || (err && err.message) || 'worker error';
  if (onError) onError(String(text));
  for (var k in pending) {
    if (Object.prototype.hasOwnProperty.call(pending, k)) {
      pending[k].reject(new Error(String(text)));
    }
  }
  pending = {};
};

function call(op, args) {
  return new Promise(function (resolve, reject) {
    var id = seq++;
    pending[id] = { resolve: resolve, reject: reject };
    worker.postMessage({ id: id, op: op, args: args || {} });
  });
}

function whenReady() {
  if (ready) return Promise.resolve();
  return new Promise(function (resolve) { readyWaiters.push(resolve); });
}

module.exports = {
  call: call,
  whenReady: whenReady,
  setErrorHandler: function (fn) { onError = fn; },
  isReady: function () { return ready; },
};

// 主动发起 init，触发 Worker 加载 wasm 并回 ready（否则 whenReady 永远挂起）
worker.postMessage({ id: seq++, op: 'init', args: {} });
