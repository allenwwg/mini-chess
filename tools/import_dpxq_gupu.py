#!/usr/bin/env python3
"""导入东萍象棋网（dpxq.com）古谱全集到路线库。

8 套古谱的 ASCII 别名目录（无需登录）：
  /hldcg/share/xiangqigupu/{shiqingyaqu,zhuxiangzhai,juzhongmi,
      yuanshenhaikuo,taolueyuanji,xinwucanpian,lankeshenji,mengrushenji}/
目录页（gb2312）列出全部单局链接 /hldcg/search/view_u_<id>.html。

单局页 DhtmlXQ 格式（与象棋道同源，复用 import_xqdao 的解码）：
  [DhtmlXQ_binit] 64 字符 32 对「列 行」，列 9 = 空槽；
  着法在 <script> 的 var DhtmlXQ_movelist 中，两种形态：
    1) 变着段 '[0_1_0]4505...[/0_1_0][0_4_1]...' —— 第 3 位为 0 的段是主变；
    2) '[DhtmlXQ_movelist]0700...[/DhtmlXQ_movelist]' —— 直接取数字。

逐手引擎合法验证（红先失败则黑先），按 moves+start 去重后合并。

用法:
    python tools/import_dpxq_gupu.py --max-games 30 --dry-run
    python tools/import_dpxq_gupu.py --workers 8
"""
import argparse
import concurrent.futures as cf
import contextlib
import io
import json
import os
import re
import shutil
import sys
import time
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, 'tools'))

from classic_book import ClassicBook, INITIAL_FLAT, board_key  # noqa: E402
from import_xqdao import (binit_to_board, movelist_to_uci,  # noqa: E402
                          get_tag, _get_engine)
from pro_opening_book import ProOpeningBook  # noqa: E402

UA = ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
      '(KHTML, like Gecko) Chrome/125.0 Safari/537.36')
BASE = 'http://www.dpxq.com'
GUPUS = {
    'shiqingyaqu': '适情雅趣', 'zhuxiangzhai': '竹香斋',
    'juzhongmi': '橘中秘', 'yuanshenhaikuo': '渊深海阔',
    'taolueyuanji': '韬略元机', 'xinwucanpian': '心武残编',
    'lankeshenji': '烂柯神机', 'mengrushenji': '梦入神机',
}


def fetch(url, retries=6, timeout=25):
    """带退避重试；识别东萍反爬提示页（返回 200 但内容是登录提示）。"""
    last = None
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url, headers={'User-Agent': UA})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                raw = r.read()
            s = None
            for enc in ('gb18030', 'utf-8', 'gbk'):
                try:
                    s = raw.decode(enc)
                    break
                except UnicodeDecodeError:
                    continue
            if s is None:
                s = raw.decode('gb18030', 'replace')
            if 'AI爬虫机器人' in s or '请先登陆' in s:
                raise RuntimeError('anti-bot page')
            return s
        except Exception as exc:
            last = exc
            if attempt < retries - 1:
                time.sleep(min(2 ** attempt, 16))
    raise last


def extract_movelist(text):
    """取主变着法数字串。"""
    m = re.search(r"var\s+DhtmlXQ_movelist\s*=\s*'([^']*)'", text)
    raw = m.group(1) if m else get_tag(text, 'movelist')
    if not raw:
        return ''
    # 形态 1：变着段 [0_1_0]...[/0_1_0] —— 第 3 位为 0 的是主变
    segs = re.findall(r'\[(\d+)_(\d+)_(\d+)\]([^\[]*?)\[/', raw)
    if segs:
        main = ''.join(s[3] for s in segs if s[2] == '0')
        return main
    # 形态 2：[DhtmlXQ_movelist]...[/DhtmlXQ_movelist]
    m2 = re.search(r'\[DhtmlXQ_movelist\]([^\[]*)\[', raw)
    return m2.group(1) if m2 else re.sub(r'\D', '', raw)


def parse_game(url, text, event):
    """解析单局；返回 (line|None, error|None)。"""
    title = get_tag(text, 'title')
    try:
        board = binit_to_board(get_tag(text, 'binit'))
        digits = extract_movelist(text)
        moves = movelist_to_uci(digits)
    except (ValueError, IndexError) as exc:
        return None, {'url': url, 'title': title, 'error': f'parse: {exc}'}
    if not moves:
        return None, {'url': url, 'title': title, 'error': 'no moves'}

    g = _get_engine()

    def replay(player):
        g.init_board()
        for r in range(10):
            g.board[r] = list(board[r])
        g.recalc_zobrist()
        g.move_history = []
        g.current_player = player
        if not g.get_all_legal_moves():
            return False
        for uci in moves:
            mv = ProOpeningBook.uci_to_engine(uci)
            if tuple(mv) not in (tuple(m[:4]) for m in g.get_all_legal_moves()):
                return False
            g.make_move(*mv, track_check=False)
        return True

    first = 'red'
    if not replay('red'):
        if not replay('black'):
            return None, {'url': url, 'title': title, 'error': 'illegal moves'}
        first = 'black'

    start = board_key(board)
    line = {
        'source': '东萍古谱',
        'name': (title or '').strip(),
        'moves': moves,
        'result': get_tag(text, 'result').strip(),
        'tags': {'type': '残局' if start != INITIAL_FLAT else '全局',
                 'origin': 'dpxq', 'event': event,
                 'round': get_tag(text, 'round'),
                 'class': get_tag(text, 'class'),
                 'url': url, 'first': first},
        'weight': 1,
    }
    if start != INITIAL_FLAT:
        line['start'] = start
    return line, None


def list_all_items():
    """遍历 8 套古谱目录，返回 [(url, event, title), ...]。"""
    items = []
    for slug, event in GUPUS.items():
        url = f'{BASE}/hldcg/share/xiangqigupu/{slug}/'
        try:
            text = fetch(url)
        except Exception as exc:
            print(f'  [WARN] 目录失败 {url}: {exc}')
            continue
        found = []
        for m in re.finditer(
                r'<a[^>]*href="((?:https?://www\.dpxq\.com)?/hldcg/search/view_u_\d+\.html)"[^>]*>(.*?)</a>',
                text, re.S | re.I):
            title = re.sub(r'<[^>]+>', '', m.group(2)).strip()
            href = m.group(1)
            url = href if href.startswith('http') else BASE + href
            found.append((url, event, title))
        # 去重（目录页可能重复列同一链接）
        seen = set()
        uniq = []
        for u, e, t in found:
            if u not in seen:
                seen.add(u)
                uniq.append((u, e, t))
        print(f'  {event}: {len(uniq)} 局')
        items.extend(uniq)
        time.sleep(0.3)
    return items


def fetch_page(url):
    try:
        return url, fetch(url), None
    except Exception as exc:
        return url, None, f'fetch: {exc}'


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--out', default=os.path.join(ROOT, 'data', 'classic_book.json'))
    ap.add_argument('--max-games', type=int, default=0)
    ap.add_argument('--workers', type=int, default=2)
    ap.add_argument('--only', default='', help='仅导入指定书名（逗号分隔），如 竹香斋,橘中秘')
    ap.add_argument('--dry-run', action='store_true')
    args = ap.parse_args()

    print('列出古谱目录...')
    items = list_all_items()
    if args.only:
        wanted = set(args.only.split(','))
        items = [it for it in items if it[1] in wanted]
    if args.max_games:
        items = items[:args.max_games]
    print(f'待抓取: {len(items)} 局 (workers={args.workers})')

    pages = []
    bad = []
    with cf.ThreadPoolExecutor(args.workers) as pool:
        for i, (url, text, err) in enumerate(
                pool.map(fetch_page, [u for u, _, _ in items]), 1):
            if err:
                bad.append({'url': url, 'error': err})
            else:
                pages.append((url, text))
            if i % 200 == 0:
                print(f'  抓取 {i}/{len(items)}')
            time.sleep(0.15)  # 节流，避免触发 503

    events = {u: e for u, e, _ in items}
    good = []
    for i, (url, text) in enumerate(pages, 1):
        line, err = parse_game(url, text, events[url])
        if err:
            bad.append(err)
        else:
            good.append(line)
        if i % 200 == 0:
            print(f'  解析 {i}/{len(pages)}，成功 {len(good)} / 失败 {len(bad)}')

    print(f'成功 {len(good)} 局 / 失败 {len(bad)} 局')
    if bad:
        report = os.path.splitext(args.out)[0] + '_dpxq_errors.json'
        with open(report, 'w', encoding='utf-8') as f:
            json.dump(bad, f, ensure_ascii=False, indent=2)
        print('失败明细:', report)
        for e in bad[:10]:
            print('  [FAIL]', e)
    if args.dry_run or not good:
        return

    # 合并（按 moves+start 去重；与已有路线同着法同起点的跳过）
    book = ClassicBook(path=args.out)
    known = {(tuple(l['moves']), l.get('start', '')) for l in book.lines}
    added = 0
    for line in good:
        key = (tuple(line['moves']), line.get('start', ''))
        if key in known:
            continue
        known.add(key)
        item = {k: line[k] for k in ('source', 'name', 'moves', 'result',
                                     'tags', 'weight')}
        if line.get('start'):
            item['start'] = line['start']
        book.lines.append(item)
        added += 1
    if added:
        shutil.copy2(args.out, args.out + '.bak_dpxq')
        book._rebuild()
        book.meta = dict(book.meta, sources=list(book.get_stats()['sources'].keys()),
                         game_count=len(book.lines))
        book.save(args.out)
    print(f'新增 {added} 局 -> {args.out}')
    print(json.dumps(book.get_stats(), ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
