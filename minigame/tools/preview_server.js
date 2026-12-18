/* 极简静态服务器，用于本地试玩 preview.html（无第三方依赖）。
 * 用法：node tools/preview_server.js [port]  默认 8123 */
'use strict';
const http = require('http');
const fs = require('fs');
const path = require('path');
const root = path.join(__dirname, '..');
const port = Number(process.argv[2]) || 8123;

const MIME = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'application/javascript; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.wasm': 'application/wasm',
  '.br': 'application/octet-stream',
  '.png': 'image/png',
};

http.createServer(function (req, res) {
  let urlPath = decodeURIComponent((req.url || '/').split('?')[0]);
  if (urlPath === '/') urlPath = '/preview.html';
  const file = path.join(root, urlPath.replace(/^\/+/, ''));
  // 防目录穿越
  if (!file.startsWith(root)) { res.writeHead(403); res.end('forbidden'); return; }
  fs.readFile(file, function (err, data) {
    if (err) { res.writeHead(404); res.end('not found: ' + urlPath); return; }
    res.writeHead(200, { 'Content-Type': MIME[path.extname(file)] || 'application/octet-stream' });
    res.end(data);
  });
}).listen(port, function () {
  console.log('preview server: http://localhost:' + port + '/preview.html');
});
