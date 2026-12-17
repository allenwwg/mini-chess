# -*- coding: utf-8 -*-
"""tools/ocr_danmaku.py — 直播间 OCR 弹幕桥接（只读屏幕，不碰平台协议）。

把抖音/直播伴侣窗口里的评论区域截屏 → RapidOCR 识别 → 解析出
「昵称/评论/进房/礼物」→ 打到 chess_server 的 /live/vote_from_text 和
/live/control，由服务端决定直接计票还是进待确认队列。

用法（PowerShell）：
  # 先拍一帧调 ROI（不依赖 OCR，直接存图）：
  python tools/ocr_danmaku.py --roi 60,900,700,420 --once --dump tools/roi.png

  # 连续读屏（默认 0.6s 一帧）：
  python tools/ocr_danmaku.py --roi 60,900,700,420 --room default --interval 0.6

  # 离线测试一张截图：
  python tools/ocr_danmaku.py --image tools/roi.png --room default --once

依赖：pip install rapidocr_onnxruntime pillow
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

if hasattr(sys.stdout, 'reconfigure'):
    try:
        sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    except (ValueError, OSError):
        pass


def parse_args():
    ap = argparse.ArgumentParser()
    ap.add_argument('--roi', default='60,900,700,420',
                    help='屏幕区域 x,y,w,h（先 --dump 一帧调准）')
    ap.add_argument('--room', default='default')
    ap.add_argument('--base', default='http://127.0.0.1:5000')
    ap.add_argument('--interval', type=float, default=0.6)
    ap.add_argument('--conf', type=float, default=0.55,
                    help='OCR 文本置信度下限')
    ap.add_argument('--image', default='', help='离线单图模式')
    ap.add_argument('--once', action='store_true')
    ap.add_argument('--dump', default='', help='把截屏/输入图另存到该文件后退出')
    ap.add_argument('--fan-names', default='', help='本地粉丝昵称名单（每行一个）')
    ap.add_argument('--no-send', action='store_true', help='只打印识别结果，不上报')
    ap.add_argument('--debug', action='store_true', help='打印每一帧全部 OCR 文本与置信度')
    ap.add_argument('--profile', choices=['chat', 'gift', 'rank', 'all'], default='all',
                    help='chat=评论区全功能；gift=礼物；rank=榜一变化；all=不限制')
    return ap.parse_args()


def post(base, path, payload):
    req = urllib.request.Request(
        base + path, data=json.dumps(payload).encode('utf-8'),
        headers={'Content-Type': 'application/json'}, method='POST')
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return json.load(r)
    except (urllib.error.URLError, ValueError) as exc:
        print('[post %s] failed: %s' % (path, exc), file=sys.stderr)
        return None


def fetch_context(base, room):
    """从房间拿当前棋盘与轮次方（供口语招法识别用）；失败返回空。"""
    try:
        req = urllib.request.Request(
            base + '/live/pull?room=' + urllib.parse.quote(room))
        with urllib.request.urlopen(req, timeout=5) as r:
            d = json.load(r)
        st = d.get('state') or {}
        board = st.get('board')
        if isinstance(board, list) and len(board) == 10:
            return {'board': board, 'side': st.get('current_player') or 'red'}
    except Exception:
        pass
    return {}


def load_names(path):
    if not path or not os.path.exists(path):
        return set()
    with open(path, encoding='utf-8') as f:
        return {s.strip() for s in f if s.strip() and not s.startswith('#')}


# OCR 常把「进入」识别成「进人」，且直播伴侣可能显示「欢迎XX进入直播间」
_ENTER_RE = re.compile(
    r'进入直播间|进直播间|进人直播间|加入直播间|来到直播间|进场|来了|欢迎.{0,12}(进入|进人|来了|加入)|(^|[^不没])进入(?![读评])'
)
_GIFT_RE = re.compile(r'送出|赠送|送给')
_LIKE_RE = re.compile(r'点赞|点了赞|给.*赞')
_FOLLOW_RE = re.compile(r'关注|已关注|点关注|加关注|关注主播')
_STAR_RE = re.compile(r'小星星|星星|✨')
_RESIGN_RE = re.compile(r'认输|投降|投了')
_DRAW_RE = re.compile(r'求和|和棋吧')
_TAKEBACK_RE = re.compile(r'悔棋|撤销|撤回|走错了|重走')
# 榜单第一行：OCR 按行合并后通常是「1 观众名 12345」或「1 观众名」
_RANK_ROW_RE = re.compile(r'^\s*1\s*[.、:：]?\s*([^\s]{1,12})(?=\s|$)')
# 评论分组：加入红方/黑方阵营（只认明确意图，避免「红方这步好」误触发）
_TEAM_RED_RE = re.compile(r'^(加|站|我要|报名|加入)?\s*(红方|红组|红|红棋)\s*(组|方)?[!！。.]?$')
_TEAM_BLACK_RE = re.compile(r'^(加|站|我要|报名|加入)?\s*(黑方|黑组|黑|黑棋)\s*(组|方)?[!！。.]?$')
# 只认明确的灯牌/粉丝团徽章文字，避免"我是粉丝"这类普通评论被误加权
_FAN_RE = re.compile(r'粉丝团\s*\d|灯牌\s*\d|\d+\s*级\s*粉丝')
# 判断一行是否「只有昵称」：含任何评论关键词就不再与下一行合并
_NICK_ONLY_RE = re.compile(r'^[\w\u4e00-\u9fff\-]{1,10}$')
_MSG_TOKEN_RE = re.compile(
    r'进入|进人|来了|加入|送|赞|星星|认输|投降|求和|和棋|悔棋|撤销|撤回|'
    r'红方|黑方|拱|挺|上|下|进|退|平|[马炮车兵卒相象仕士帅将]'
)
# 直播伴侣右栏占位文案：不是真实观众消息，必须过滤，否则会误触发互动
_PLACEHOLDER_RE = re.compile(
    r'展示本场直播|展示本场|评论互动消息|礼物消息|在线观众榜|说点什么|暂无|全部'
)


def split_line(line):
    """拆出 (昵称, 文本)。抖音评论常见 '昵称：评论' / '昵称 评论'。"""
    for sep in ('：', ':'):
        if sep in line:
            a, b = line.split(sep, 1)
            a, b = a.strip(), b.strip()
            if a and b and len(a) <= 12:
                return a, b
    # OCR 常把冒号识别成空格或漏掉；只在「短昵称 + 空白 + 内容」时拆，避免误伤正常评论
    m = re.match(r'^([\w\u4e00-\u9fff\-]{1,12})\s+(.+)$', line.strip())
    if m and len(m.group(2).strip()) > 1:
        return m.group(1).strip(), m.group(2).strip()
    return '', line.strip()


def ocr_lines(result):
    """把 RapidOCR 的文本框按行合并。

    直播伴侣常把昵称和评论识别成两个框（上下两行或同一行分散），
    逐框处理会把「昵称」和「评论」拆成两条无效事件。这里先按 y 合并成一行，
    再把「短昵称行 + 下一行内容」合成「昵称：评论」。
    """
    rows = []
    for item in (result or []):
        try:
            box = item[0]
            text = str(item[1]).strip()
            score = float(item[2])
        except (IndexError, TypeError, ValueError):
            continue
        if not text:
            continue
        try:
            xs = [float(p[0]) for p in box]
            ys = [float(p[1]) for p in box]
            x = sum(xs) / len(xs)
            y = sum(ys) / len(ys)
            h = max(ys) - min(ys)
        except (TypeError, ValueError, IndexError, ZeroDivisionError):
            x = y = h = 0.0
        rows.append({'text': text, 'score': score, 'x': x, 'y': y, 'h': h})
    rows.sort(key=lambda r: (r['y'], r['x']))
    lines = []
    for r in rows:
        tol = max(16.0, (lines[-1]['h'] if lines else 0) * 0.6)
        if lines and abs(r['y'] - lines[-1]['y']) <= tol:
            lines[-1]['parts'].append(r)
            lines[-1]['y'] = (lines[-1]['y'] + r['y']) / 2
            lines[-1]['h'] = max(lines[-1]['h'], r['h'])
        else:
            lines.append({'parts': [r], 'y': r['y'], 'h': r['h']})
    out = []
    for ln in lines:
        parts = sorted(ln['parts'], key=lambda p: p['x'])
        # 保留空格边界：直播伴侣常把昵称和评论分成相邻文本框，
        # 合并成「观众甲 拱三兵」后 split_line 才能拆出昵称与评论。
        text = ' '.join(p['text'] for p in parts).strip()
        if text:
            out.append((text, min(p['score'] for p in parts)))
    # 昵称单独一行 + 评论下一行 → 合成一条
    merged = []
    i = 0
    while i < len(out):
        text, score = out[i]
        if (i + 1 < len(out) and _NICK_ONLY_RE.fullmatch(text)
                and not _MSG_TOKEN_RE.search(text)
                and '：' not in text and ':' not in text
                and len(out[i + 1][0]) > 1):
            merged.append((text + '：' + out[i + 1][0], min(score, out[i + 1][1])))
            i += 2
        else:
            merged.append((text, score))
            i += 1
    return merged


def rank_leader(lines, conf=0.0):
    """从榜单 OCR 行中找第一名昵称；只认明确的「1 昵称 ...」格式。"""
    for text, score in lines:
        if score < conf or not text or _PLACEHOLDER_RE.search(text):
            continue
        m = _RANK_ROW_RE.match(text)
        if m:
            name = m.group(1).strip()
            if name and name not in ('在线观众榜',):
                return name
    return None


def main():
    args = parse_args()
    from PIL import ImageGrab

    if args.image:
        img = ImageGrab.open(args.image).convert('RGB') if hasattr(ImageGrab, 'open') else None
        if img is None:
            from PIL import Image
            img = Image.open(args.image).convert('RGB')
    else:
        try:
            x, y, w, h = [int(v) for v in args.roi.split(',')]
        except ValueError:
            print('bad --roi, use x,y,w,h', file=sys.stderr)
            return 2
        img = ImageGrab.grab(bbox=(x, y, x + w, y + h)).convert('RGB')

    if args.dump:
        img.save(args.dump)
        print('saved frame -> %s (%dx%d)' % (args.dump, img.width, img.height))
        if args.once:
            return 0

    try:
        from rapidocr_onnxruntime import RapidOCR
    except ImportError:
        print('需要 OCR 引擎：pip install rapidocr_onnxruntime', file=sys.stderr)
        return 2
    engine = RapidOCR()

    fans = load_names(args.fan_names)
    seen = {}          # (viewer,text) -> 上次上报时间（去重叠帧）
    last_rank_name = None
    last_rank_ts = 0.0
    last_text = ''
    last_kind = ''
    print('OCR 桥接启动 room=%s roi=%s profile=%s conf=%.2f interval=%.2f（Ctrl+C 退出）' %
          (args.room, args.image or args.roi, args.profile, args.conf, args.interval))

    def heartbeat(text='', kind=''):
        if args.no_send:
            return
        post(args.base, '/live/ocr_heartbeat', {
            'room': args.room, 'profile': args.profile,
            'roi': args.image or args.roi, 'interval': args.interval,
            'conf': args.conf, 'last_text': text[:120], 'last_kind': kind[:32],
        })

    def check_rank(frame_lines, now):
        """榜一变化检测；rank 与 all 两路共用。"""
        nonlocal last_rank_name, last_rank_ts
        leader = rank_leader(frame_lines, args.conf)
        if leader and leader != last_rank_name and now - last_rank_ts > 30:
            if not args.no_send:
                post(args.base, '/live/event', {
                    'room': args.room, 'kind': 'rank',
                    'viewer': leader, 'text': leader,
                })
            print('[RANK] 榜一变化: %s' % leader)
            last_rank_name = leader
            last_rank_ts = now
        return leader

    while True:
        now = time.time()
        if len(seen) > 500:   # 长时间直播：清掉 60 秒前的去重记录
            cutoff = now - 60
            for k in [k for k, t in seen.items() if t < cutoff]:
                del seen[k]
        if not args.image:
            img = ImageGrab.grab(bbox=(x, y, x + w, y + h)).convert('RGB')
        if not args.no_send and args.profile != 'rank':
            ctx = fetch_context(args.base, args.room)
        result, _elapse = engine(img)
        lines = ocr_lines(result)
        # 榜单 profile：只在榜一昵称变化时上报，忽略全部评论/投票/对局控制
        if args.profile == 'rank':
            leader = check_rank(lines, now)
            heartbeat(leader or last_text, 'rank' if leader else '')
            if args.once or args.image:
                break
            time.sleep(max(0.1, args.interval))   # 之前 rank 分支漏了 sleep，会空转
            continue
        if args.profile == 'all':
            check_rank(lines, now)   # all 合并三路，顺带监测榜一
        if args.debug:
            if not lines:
                print('[OCR] 本帧无文本（检查 --roi 是否框住评论栏，或降低 --conf）')
            for dbg_text, dbg_score in lines:
                print('[OCR %.2f] %s%s' % (dbg_score, dbg_text,
                      '  <低于阈值>' if dbg_score < args.conf else ''))
        for text, score in lines:
            if not text or score < args.conf:
                continue
            if _PLACEHOLDER_RE.search(text):
                continue
            viewer, msg = split_line(text)
            if not msg or _PLACEHOLDER_RE.search(msg):
                continue
            key = (viewer, msg)
            if now - seen.get(key, 0) < 30:
                continue
            seen[key] = now
            last_text = msg
            last_kind = ''
            fan = bool(_FAN_RE.search(text)) or (viewer in fans)
            print('[%.2f]%s%s: %s' % (score, viewer + ' ' if viewer else '',
                                      '[粉丝]' if fan else '', msg))

            if not args.no_send:
                who = viewer or '观众'
                gift_only = (args.profile == 'gift')
                chat_only = (args.profile == 'chat')
                # gift profile 只做「礼物/点赞/关注/小星星」，绝不解析投票/评论/对局控制
                kind = None
                if _GIFT_RE.search(msg):
                    kind = 'gift'
                elif _LIKE_RE.search(msg):
                    kind = 'like'
                elif _FOLLOW_RE.search(msg):
                    kind = 'follow'
                elif _STAR_RE.search(msg):
                    kind = 'star'
                if gift_only or kind in ('gift', 'like', 'follow', 'star'):
                    # 礼物/点赞/关注/星星：只上报事件，不当评论投票（避免刷待确认队列）。
                    # gift 档原本如此；all 合并三路后也必须保持，否则礼物文本会被
                    # 当成低置信投票灌进 pending 队列。
                    if kind:
                        last_kind = kind
                        post(args.base, '/live/event', {
                            'room': args.room, 'kind': kind,
                            'viewer': who, 'text': msg})
                    continue
                # 以下为 chat/all profile
                # 阵营识别优先（短句精确匹配），分组成功直接 join 并播报
                team = None
                if _TEAM_RED_RE.fullmatch(msg):
                    team = 'red'
                elif _TEAM_BLACK_RE.fullmatch(msg):
                    team = 'black'
                if team:
                    last_kind = 'team_join'
                    jr = post(args.base, '/live/team/join', {
                        'room': args.room, 'viewer': who, 'team': team})
                    if jr and jr.get('ok') and jr.get('changed'):
                        post(args.base, '/live/event', {
                            'room': args.room, 'kind': 'team_join',
                            'viewer': who, 'text': team})
                    continue   # 分组评论不再当普通评论/投票
                if kind is None:
                    if _ENTER_RE.search(msg):
                        kind = 'welcome'
                    elif _RESIGN_RE.search(msg):
                        kind = 'resign'
                    elif _DRAW_RE.search(msg):
                        kind = 'draw'
                    elif _TAKEBACK_RE.search(msg):
                        kind = 'takeback'
                if kind:
                    last_kind = kind
                    post(args.base, '/live/event', {
                        'room': args.room, 'kind': kind,
                        'viewer': who, 'text': msg})
                # 评论同时尝试解析为投票（有回合才计票，非回合评论由状态机处理）
                if not chat_only or kind is None or kind in ('like', 'star', 'gift'):
                    post(args.base, '/live/vote_from_text', {
                        'room': args.room, 'viewer': who,
                        'text': msg, 'confidence': score, 'fan': fan,
                        'board': ctx.get('board'), 'side': ctx.get('side')})
                if kind == 'comment' or (kind is None and not _RESIGN_RE.search(msg)
                                         and not _DRAW_RE.search(msg)):
                    post(args.base, '/live/control', {
                        'room': args.room, 'type': 'comment',
                        'viewer': who, 'text': msg})
        heartbeat(last_text, last_kind)
        if args.once or args.image:
            break
        time.sleep(max(0.1, args.interval))
    return 0


if __name__ == '__main__':
    sys.exit(main())
