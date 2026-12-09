# Cloudflare ↔ 国内服务器打通方案总结

> **项目**：中国象棋在线对弈（`https://2v2.ai/chess/`）
> **源站**：阿里云 `8.153.175.156`（Alibaba Cloud Linux 3）
> **日常发布流程**：见 [deploy.md](deploy.md)（凭据、部署脚本、验证与回滚）
> **日期**：2026-12-07

---

## 一、问题本质

阿里云对**未 ICP 备案域名**的 TLS SNI 做网络层 RST 阻断：

```
Cloudflare 回源 → TLS ClientHello (SNI = "2v2.ai") → 阿里云识别未备案域名 → RST 连接
→ Cloudflare 握手失败 → Error 525
```

### 关键实验（定位过程）

| 测试 | 结果 | 结论 |
|---|---|---|
| SNI = IP (`8.153.175.156`) | ✅ 200 | 网络层正常 |
| SNI = 域名 (`2v2.ai`) | ❌ RST | SNI 阻断 |
| 换 IP 证书 (SAN=IP) | ❌ 525 | 非证书问题 |
| 换自签名 (SAN=域名+IP) | ❌ 525 | 非证书问题 |
| 换 RSA/ECDSA 链 | ❌ 525 | 非证书算法问题 |
| HTTP 80 端口 (无 TLS) | ✅ 200 | 确认是 TLS SNI 层阻断 |
| nginx debug 日志 | CF 节点连入后 **握手阶段被 reset** | 链路层 RST |

**结论**：问题完全不在服务器配置，是阿里云网络层对未备案域名的 SNI 阻断。

---

## 二、三条路对比

| 方案 | 原理 | 优点 | 缺点 | 状态 |
|---|---|---|---|---|
| **① Cloudflare Tunnel** | 源站**出站**连 CF，绕过入站 TLS | 零配置、免备案、免开端口、自动加密 | 需在源站跑 cloudflared | ✅ **已采用** |
| ② Flexible 模式 | CF 走 HTTP 回源（无 TLS 无 SNI） | 无需装软件 | CF→源站明文、需改 80 端口 | 备选 |
| ③ ICP 备案 | 正规备案后阿里云放行 | 根治、可直连 | 周期 2-4 周、需材料 | 长期方案 |

---

## 三、最终架构（Cloudflare Tunnel）

```
用户浏览器
  ↓ HTTPS (SNI=2v2.ai，CF 边缘不受阿里云管辖)
Cloudflare Edge
  ↓ QUIC/HTTP2 隧道（源站出站连接，无明文 SNI）
cloudflared（源站常驻进程，systemd 守护）
  ↓ HTTP 127.0.0.1:8080（本地回环）
nginx (粘性路由) → 4×gunicorn (Flask) → WASM R6 引擎（浏览器本地）
```

### 为什么能绕过阻断

- 阿里云只拦截**入站** 443 端口 TLS ClientHello 中的域名 SNI
- `cloudflared` 是**出站**连接（源站主动连 CF），走 QUIC/HTTP2 隧道
- 数据包里没有明文 SNI，阿里云网络层无法识别域名

---

## 四、配置清单

### 4.1 源站（8.153.175.156）

| 组件 | 配置 |
|---|---|
| **cloudflared** | `/usr/local/bin/cloudflared`，systemd 服务 `cloudflared-chess`（`Restart=always`，开机自启） |
| **Tunnel ingress** | `2v2.ai` → `http://127.0.0.1:8080`，`www.2v2.ai` → 同 |
| **nginx** | `127.0.0.1:8080`（内部端口，按路径分发到 Flask/激活服务） |
| **gunicorn** | 4 个实例（端口 5001-5004），各 8 线程，共 32 并发 |
| **Flask** | `/opt/chinese-chess/chess_server.py`，多用户会话（Cookie 隔离） |

### 4.2 Cloudflare

| 项 | 配置 |
|---|---|
| **DNS** | `2v2.ai` → CNAME → `<tunnel-id>.cfargotunnel.com`（Proxied 橙云） |
| **Tunnel** | `chess-2v2`，ID `3a77ffcc-202e-4a7c-aae9-4e46db03e9b4` |
| **SSL 模式** | Full（任意，Tunnel 不依赖） |

### 4.3 前端

| 项 | 配置 |
|---|---|
| **默认引擎** | WASM R6（`xq_r6core.wasm`，浏览器本地运行） |
| **并发模型** | AI 在用户浏览器计算，服务器零负载 |
| **回退** | `?wasm=0` 可切回服务器端 Python 引擎 |

---

## 五、踩坑记录（值钱）

| # | 坑 | 现象 | 解法 |
|---|---|---|---|
| 1 | **换证书无效** | IP证书/自签名/含域名证书都 525 | 根本不是证书问题，是 SNI 阻断 |
| 2 | Worker `fetch('http://IP')` | 报 1003（Workers 禁止直连 IP） | 放弃 Worker 方案，改用 Tunnel |
| 3 | Worker fetch `cfargotunnel.com` | 报 1016（Origin DNS error） | 该域名只能作 CNAME 目标，不能直连 |
| 4 | HTTP-01 验证被 CF 拦 | certbot 签域名证书报 403/520 | CF 边缘拦了 `.well-known/acme-challenge`，走不通 |
| 5 | DNS A 记录挡 CNAME | `cloudflared route dns` 报 "record exists" | 先用 API 删 A 记录再建 CNAME |
| 6 | `--overwrite-dns` 不生效 | 仍报 record exists | 用 API 直接删记录再建 |
| 7 | Wrangler OAuth 权限不足 | DNS/Zone/Origin CA 全 403 | `cloudflared login` 拿 `cert.pem`（含完整 DNS 权限） |
| 8 | `cert.pem` 不是 Bearer token | base64 解码后是 JSON（含 API token） | 解码后提取 `apiToken` 字段调 CF API |
| 9 | `cloudflared login` 需交互 | 超时 TimeoutError | 后台运行 + 输出 URL 让用户点一次 |
| 10 | 非标准端口 8443 被挡 | TCP 连接超时 | 阿里云安全组未放行，不需要改（Tunnel 不走端口） |

---

## 六、验证结果

| 测试项 | 结果 |
|---|---|
| `https://2v2.ai/chess/` | **200**（65KB 中国象棋页面） |
| `https://2v2.ai/chess/api/board` | **200** |
| `https://2v2.ai/health`（激活服务） | **200** `{"status":"ok"}` |
| 3 人同时连接 | `s1:200 s2:200 s3:200`（并发正常） |
| 20 并发压测 | **20/20 全部 200** |
| 多用户独立棋盘 | A 走棋 B 不受影响（会话隔离验证通过） |
| WASM R6 默认引擎 | 页面默认选中 `wasm-r6` |

---

## 七、日常运维

```bash
# 查看 tunnel 状态
systemctl status cloudflared-chess

# 查看 tunnel 日志
journalctl -u cloudflared-chess -n 20

# 重启 tunnel
systemctl restart cloudflared-chess

# 查看所有 chess 服务
systemctl status chess-server-{1,2,3,4}

# 测试访问
curl -o /dev/null -w "%{http_code}" https://2v2.ai/chess/
```

---

## 八、架构扩展

当前容量：**32 并发**（4 进程 × 8 线程），100 人同时在线完全够用（AI 在浏览器本地计算）。

如需更大规模：
- 动态增加 gunicorn 实例数（改 nginx upstream）
- 会话存储迁移到 Redis（支持跨进程共享）
- 加 Cloudflare Cache（静态资源 CDN 加速）
