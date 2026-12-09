# 中国象棋在线对弈 —— 部署方法

> 本文记录把本地 `e:\works\chess` 的改动发布到线上 `https://2v2.ai/chess/` 的标准流程。
> 网络链路背景见 [cloudflare-china-tunnel.md](cloudflare-china-tunnel.md)。

## 一、线上架构

```
用户浏览器 (https://2v2.ai/chess/)
  → Cloudflare Edge → cloudflared 隧道（源站出站，绕过 SNI 阻断）
  → nginx 127.0.0.1:8080（按 /chess/ 路径分发）
  → 4 × gunicorn (chess-server-1~4, 127.0.0.1:5001~5004)
  → Flask chess_server.py（AI 默认在浏览器 WASM 本地计算）
```

- 源站：阿里云 `8.153.175.156`（Alibaba Cloud Linux 3），SSH `root:22`
- 站点目录：`/opt/chinese-chess/`，Python 环境：`/opt/chinese-chess/venv/bin/`
- 服务：`systemctl restart chess-server-1 chess-server-2 chess-server-3 chess-server-4`
- 每个服务 1 worker × 8 线程（`gunicorn --workers 1 --threads 8 --bind 127.0.0.1:500X`）
- nginx upstream：`/etc/nginx/conf.d/tunnel8080.conf` 中 5001~5004 四路

## 二、凭据

- SSH 用户 `root`，密码**不写入任何脚本或文档**，通过环境变量 `DEPLOY_PWD` 注入：

```bat
:: Windows cmd（密码只在本次命令行的环境变量里，不落盘）
cmd /c "set DEPLOY_PWD=<密码>&& e:\works\stocker\.venv\Scripts\python.exe e:\works\chess\tools\_deploy_xxx.py"
```

- 所有部署脚本统一用 `paramiko` 连接：`PWD = os.environ.get('DEPLOY_PWD', '')`
- 本机需 `e:\works\stocker\.venv\Scripts\python.exe`（已装 paramiko 5.x）；项目自身无 venv

## 三、部署脚本一览（都在 `tools/`）

| 脚本 | 用途 |
|---|---|
| `_deploy_study.py` | 全量部署：6 个 py/html + 57MB `classic_book.json`（gzip 上传），重启+验证 |
| `_deploy_1209.py` | 前端 + WASM 二进制（`xq.wasm`/`xq_r6core.wasm`）部署，附带 md5/nginx 验证 |
| `_deploy_multiuser.py` | 初次建 systemd 服务 + gunicorn 配置 |
| `_deploy_fix_links.py` | 只改少量文件的最小部署（备份 → 上传 → 重启 → 验证），本次修链接即用此脚本 |
| `_deploy_*.py`（其余） | 历次 TLS/证书/DNS/tunnel 排查时的一次性脚本，按需参考 |

新增部署需求时，复制 `_deploy_fix_links.py` 改 `FILES` 列表即可。

## 四、标准部署流程

1. **本地先验证**（不要直接传）：
   - 本地起服务：`set CHESS_DEBUG=0 && set CHESS_PORT=5199 && python chess_server.py`
   - `curl` 验证路由；涉及 UI 的改动用真实浏览器（agent-browser）走一遍主页→目标页交互
2. **备份远端**：脚本会自动在 `/opt/chinese-chess/backup_<时间戳>/` 备份要覆盖的文件。
   ⚠️ 备份的 `cp` 目标路径是 `%s/backup_%s/`，占位符应为 `(REMOTE, f, REMOTE, TS)`——
   写成 `TS` 会把文件拷到不存在的相对路径且被 `2>/dev/null` 吞掉，`rc=0` 假成功。
   备份命令**不要**加 `; true` 掩盖失败，应检查返回码。
3. **上传**：SFTP `put` 覆盖；大 JSON 先 gzip（见 `_deploy_study.py`），WASM 二进制传后 md5 比对。
4. **重启服务**：`systemctl restart chess-server-{1,2,3,4}`；确认全部 `active running`。
5. **服务器端验证**（脚本内自动跑）：

```bash
curl -s -o /dev/null -w "%{http_code}" http://127.0.0.1:5001/study.html
curl -s http://127.0.0.1:5001/api/book/stats | head -c 200
curl -s -o /dev/null -w "%{http_code}" http://127.0.0.1:8080/chess/   # 经 nginx
```

6. **公网验证**（本机执行）：

```bat
curl.exe -s -o NUL -w "%{http_code}" https://2v2.ai/chess/
curl.exe -s -o NUL -w "%{http_code}" https://2v2.ai/chess/study.html
curl.exe -s -o NUL -w "%{http_code}" https://2v2.ai/chess/api/book/stats
```

   再用真实浏览器（手机视口 390×844）点一遍关键交互，确认不只是 HTTP 200。

7. **回滚**：远端备份目录里有旧文件，`sftp.put` 传回后重启服务；
   本地改动未 commit 时也可用 `git show HEAD:<文件>` 取回旧版。

## 五、前端路径铁律（子路径部署 `/chess/`）

本次"学习谱子按钮失效、棋谱页卡加载"的根因就是前端写死绝对路径。发布前务必检查：

- ❌ `href="/study"` → 会跳到 `https://2v2.ai/study`，nginx 不分发
- ✅ `href="study.html"`（相对路径），根路径、子路径、`file://` 直开都正确
- ❌ `fetch('/api/book/...')` → 子路径下打到 `https://2v2.ai/api/...`，404
- ✅ 统一用 `API_BASE` 计算基址：

```js
// index.html：本页 URL 以目录结尾（/chess/）
const API_BASE = (location.protocol === 'file:' ||
    location.hostname === 'localhost' || location.hostname === '127.0.0.1')
    ? 'http://localhost:5000/api'
    : (location.pathname.replace(/\/$/, '') + '/api');

// study.html：本页 URL 以文件名结尾（/chess/study.html），同源相对
const API_BASE = location.protocol === 'file:'
    ? 'http://localhost:5000/api'
    : location.pathname.replace(/[^/]*$/, '') + 'api';
```

- `chess_server.py` 里页面路由要同时注册 `/study` 和 `/study.html` 两个别名
- 新增页面/接口时都按这个模式写，先在浏览器核对链接解析出的 `a.href` 是否为 `/chess/...`

## 六、踩坑记录

| 坑 | 现象 | 解法 |
|---|---|---|
| 前端写死绝对路径 | 主页按钮 404、学习页"加载中"卡死、棋子不显示 | 相对路径 + `API_BASE`（见第五节） |
| 备份 `cp` 占位符写成 `TS` | 备份假成功（`2>/dev/null; true` 吞掉错误） | 用 `REMOTE` 并检查返回码 |
| `systemctl is-active` 只回显部分行 | 输出缓冲/截断误以为服务没起全 | 用 `systemctl list-units "chess-server*" --no-legend` 逐行确认 |
| `fetchJson` 失败静默重试 4 次 | 接口 404 表现为"加载很慢"而非报错 | 初始化加 `try/catch`，页面上显示明确错误 |
| PowerShell 传中文/`§` 给 `python -c` 会编码损坏 | SyntaxError / 路径错乱 | 用脚本文件（`git commit -F <utf8 文件>` 同理） |
| 本地 `python` 是 WindowsApps 占位 | 报 9009 | 一律用 `e:\works\stocker\.venv\Scripts\python.exe` |
| 移动端棋盘被侧栏挤没 | 侧栏固定 340px + 大格子 | `@media (max-width: 900px)` 纵向堆放、棋盘优先、格子按视口宽度算 |

## 七、日常检查命令

```bash
# 源站
systemctl list-units "chess-server*" --no-pager --no-legend
ss -tlnp | grep -E ":500[0-9]"
for p in 5001 5002 5003 5004; do curl -s -o /dev/null -w "$p:%{http_code} " http://127.0.0.1:$p/; done; echo

# 公网
curl -o /dev/null -w "%{http_code}\n" https://2v2.ai/chess/
```
