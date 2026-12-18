/* 构建脚本：把 wasm 压成 .wasm.br 到小游戏包内，并刷新关卡数据。
 * 用法：node tools/build.js  （在 minigame 目录执行） */
'use strict';
const fs = require('fs');
const path = require('path');
const zlib = require('zlib');

const root = path.join(__dirname, '..');
const wasmSrc = path.join(root, '../wasm/xq_r6core.wasm');
const wasmDstDir = path.join(root, 'wasm');
fs.mkdirSync(wasmDstDir, { recursive: true });
const br = zlib.brotliCompressSync(fs.readFileSync(wasmSrc), {
  params: { [zlib.constants.BROTLI_PARAM_QUALITY]: 11 },
});
const dst = path.join(wasmDstDir, 'xq_r6core.wasm.br');
fs.writeFileSync(dst, br);
console.log('wasm.br: ' + br.length + ' bytes -> ' + dst);
console.log('next: node tools/gen_levels.js && node tools/check_levels.js');
