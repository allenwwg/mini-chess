/* 生成浏览器预览版 preview.html：把 CommonJS 模块打包内联，模拟 tt API 与 Worker。
 * 用法：node tools/build_preview.js ，然后在本目录起静态服务器打开 preview.html。 */
'use strict';
const fs = require('fs');
const path = require('path');
const root = path.join(__dirname, '..');
function read(p) { return fs.readFileSync(path.join(root, p), 'utf8'); }
function esc(s) { return s.replace(/<\/script/gi, '<\\/script'); }

const moduleSources = {
  './js/ui.js': read('js/ui.js'),
  './js/board.js': read('js/board.js'),
  './js/levels.js': read('js/levels.js'),
  './js/engine.js': read('js/engine.js'),
  './game.js': read('game.js'),
};

const bundle = `
(function(){
  var __src = ${JSON.stringify(moduleSources)};
  var __cache = {};
  function require(id){
    if (__cache[id]) return __cache[id].exports;
    var m = { exports: {} };
    __cache[id] = m;
    (new Function('module','exports','require', __src[id]))(m, m.exports, require);
    return m.exports;
  }
  require('./game.js');
})();
`;

// Worker 端 shim：提供 worker(全局) 与 TTWebAssembly，用标准 WebAssembly 加载原始 wasm
const workerShim = `
var worker = self;
self.onmessage = function(ev){ if (typeof worker.onMessage === 'function') worker.onMessage(ev); };
var TTWebAssembly = {
  instantiate: function(p, importObj){
    return fetch('__WASM_URL__')
      .then(function(r){ if(!r.ok) throw new Error('wasm HTTP '+r.status); return r.arrayBuffer(); })
      .then(function(b){ return WebAssembly.instantiate(b, importObj); });
  }
};
`;
const workerSrc = workerShim + '\n' + read('workers/chess.js');

// 复制原始 wasm 到包内（预览用；抖音包用 .wasm.br，两者互不影响）
const wasmDir = path.join(root, 'wasm');
fs.mkdirSync(wasmDir, { recursive: true });
fs.copyFileSync(path.join(root, '../wasm/xq_r6core.wasm'), path.join(wasmDir, 'xq_r6core.wasm'));

const html = `<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1,user-scalable=no">
<title>中国象棋 · 小游戏预览版</title>
<style>
  html,body{margin:0;padding:0;background:#101418;overflow:hidden;width:100%;height:100%;}
  canvas{display:block;touch-action:none;}
  #tip{position:absolute;left:50%;top:50%;transform:translate(-50%,-50%);color:#9fb0c3;
       font:14px "Microsoft YaHei",sans-serif;display:none;text-align:center;line-height:1.8;}
</style>
</head>
<body>
<canvas id="game"></canvas>
<div id="tip">引擎加载中…</div>
<script>
(function(){
  var canvas = document.getElementById('game');
  var W = window.innerWidth, H = window.innerHeight;
  var DPR = window.devicePixelRatio || 1;
  canvas.style.width = W + 'px';
  canvas.style.height = H + 'px';

  var WORKER_SRC = ${JSON.stringify(esc(workerSrc))};

  window.tt = {
    getSystemInfoSync: function(){ return { windowWidth: W, windowHeight: H, pixelRatio: DPR }; },
    createCanvas: function(){ return canvas; },
    onTouchStart: function(cb){
      canvas.addEventListener('pointerdown', function(e){
        cb({ changedTouches: [{ clientX: e.clientX, clientY: e.clientY }] });
      });
    },
    getStorageSync: function(k){ try { return localStorage.getItem(k); } catch(e){ return null; } },
    setStorageSync: function(k,v){ try { localStorage.setItem(k, v); } catch(e){} },
    createRewardedVideoAd: function(){
      return { onClose: function(){}, show: function(){ return Promise.resolve(); },
               load: function(){ return Promise.resolve(); } };
    },
    createWorker: function(){
      var wasmUrl = new URL('wasm/xq_r6core.wasm', location.href).href;
      var src = WORKER_SRC.replace('__WASM_URL__', wasmUrl);
      var blob = new Blob([src], { type: 'application/javascript' });
      var url = URL.createObjectURL(blob);
      var real = new Worker(url);
      var facade = { postMessage: function(m){ real.postMessage(m); }, onMessage: null, onError: null };
      real.onmessage = function(ev){ if (facade.onMessage) facade.onMessage(ev); };
      real.onerror = function(ev){ if (facade.onError) facade.onError(ev); };
      real.onmessageerror = function(ev){ if (facade.onError) facade.onError({ errMsg: 'messageerror' }); };
      return facade;
    }
  };

  window.addEventListener('error', function(e){
    var tip = document.getElementById('tip');
    tip.style.display = 'block';
    tip.textContent = '预览出错：' + (e.message || 'unknown');
  });
})();
</script>
<script>
${esc(bundle)}
</script>
</body>
</html>
`;
fs.writeFileSync(path.join(root, 'preview.html'), html);
console.log('wrote preview.html (' + Math.round(html.length / 1024) + ' KB)');
console.log('open: start a static server in minigame/ then visit /preview.html');
