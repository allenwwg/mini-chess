#!/usr/bin/env python3
"""爬取象棋道（xqdao.com）古谱残局/排局，导入路线库（带自定义 start）。

数据格式（源自 dhtmlxq.js 的 B/tQZ/iQZ，已用初始局面逐槽验证）：
  binit    64 字符 = 32 对「列 行」，列 9 = 空槽，行 0 = 黑方底线；
           槽位 i 兵种固定：0-15 红（车马相仕帅仕相马车炮炮兵x5），
           16-31 黑（车马象士将士象马车炮炮卒x5）。
  movelist 每 4 位 = 「源列 源行 目标列 目标行」，行 0 = 黑方底线，
           转引擎 ICCS 需 row' = 9 - row（引擎 row 0 = 红方底线）。

每局解析后逐手用引擎合法着法验证，非法即丢弃整局（保证入库路线全部合法）。

用法:
    python tools/import_xqdao.py --max-pages 2 --dry-run
    python tools/import_xqdao.py --workers 4
    python tools/import_xqdao.py --out data/classic_endgame.json
"""
import argparse
import concurrent.futures as cf
import io
import json
import os
import re
import sys
import time
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from classic_book import ClassicBook, INITIAL_FLAT, board_key  # noqa: E402
from mini_chess import ChineseChess  # noqa: E402
from pro_opening_book import ProOpeningBook  # noqa: E402

UA = ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
      '(KHTML, like Gecko) Chrome/125.0 Safari/537.36')

LIST_URL = 'https://www.xqdao.com/gupu/'
PAGE_RE = re.compile(r'href="(/gupu/\d+/)"')
ITEM_RE = re.compile(
    r'href="(/qipu/show/\d+/)"[^>]*title="([^"]+)"')

_SLOT_PIECE = ('R', 'H', 'B', 'A', 'K', 'A', 'B', 'H', 'R', 'C', 'C',
               'P', 'P', 'P', 'P', 'P',
               'r', 'h', 'b', 'a', 'k', 'a', 'b', 'h', 'r', 'c', 'c',
               'p', 'p', 'p', 'p', 'p')

_ENGINE = None


def _decode(raw):
    for enc in ('utf-8', 'gbk', 'gb18030'):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode('utf-8', 'replace')


def fetch(url, retries=3, timeout=25):
    last = None
    for _ in range(retries):
        try:
            req = urllib.request.Request(url, headers={'User-Agent': UA})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return _decode(r.read())
        except Exception as exc:
            last = exc
            time.sleep(1.0)
    raise last


def get_tag(text, name):
    m = re.search(r'\[DhtmlXQ_%s\]([^\[\]]*)\[/DhtmlXQ_%s\]' % (name, name),
                  text, re.S)
    return m.group(1).strip() if m else ''


def binit_to_board(binit):
    s = binit.strip()
    if len(s) != 64:
        raise ValueError(f'binit 长度异常: {len(s)}')
    board = [['.'] * 9 for _ in range(10)]
    for i in range(32):
        col, row = int(s[2 * i]), int(s[2 * i + 1])
        if col == 9:
            continue
        board[9 - row][col] = _SLOT_PIECE[i]
    return board


def movelist_to_uci(moves):
    s = re.sub(r'\D', '', moves)
    out = []
    for i in range(0, len(s) - 3, 4):
        sc, sr, ec, er = s[i:i + 4]
        if int(sr) > 9 or int(er) > 9:
            raise ValueError(f'着法行号越界: {s[i:i + 4]}')
        out.append(f'{chr(ord("a") + int(sc))}{9 - int(sr)}'
                   f'{chr(ord("a") + int(ec))}{9 - int(er)}')
    return out


import contextlib  # noqa: E402


def _get_engine():
    """单进程共享引擎（仅主线程调用）：构造期静音，禁用开局库。"""
    global _ENGINE
    if _ENGINE is None:
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            _ENGINE = ChineseChess()
        for attr in ('use_pro_book', 'use_opening_book',
                     'use_classic_book', 'use_endgame_book'):
            setattr(_ENGINE, attr, False)
    return _ENGINE


def fetch_page(url):
    """线程安全的抓页（不触碰引擎）。"""
    try:
        return url, fetch(url), None
    except Exception as exc:
        return url, None, f'fetch: {exc}'


def parse_game(url, text):
    """解析单局（主线程，逐手引擎验证）；返回 (line_dict|None, error|None)。"""
    title = get_tag(text, 'title')
    event = get_tag(text, 'event')
    rnd = get_tag(text, 'round')
    result = get_tag(text, 'result')
    try:
        board = binit_to_board(get_tag(text, 'binit'))
        moves = movelist_to_uci(get_tag(text, 'movelist'))
    except (ValueError, IndexError) as exc:
        return None, {'url': url, 'title': title, 'error': f'parse: {exc}'}
    if not moves:
        return None, {'url': url, 'title': title, 'error': 'no moves'}

    g = _get_engine()

    def replay(player):
        """从起始局面按 player 先行重放；全部合法返回 True。"""
        g.init_board()
        for r in range(10):
            g.board[r] = list(board[r])
        g.recalc_zobrist()
        g.move_history = []
        g.current_player = player
        if not g.get_all_legal_moves():
            return False
        for idx, uci in enumerate(moves, 1):
            mv = ProOpeningBook.uci_to_engine(uci)
            legal = g.get_all_legal_moves()
            if tuple(mv) not in (tuple(m[:4]) for m in legal):
                return False
            g.make_move(*mv, track_check=False)
        return True

    first = 'red'
    if not replay('red'):
        if not replay('black'):  # 部分古谱黑方先走
            return None, {'url': url, 'title': title, 'error': 'illegal moves'}
        first = 'black'

    start = board_key(board)
    line = {
        'source': '象棋道古谱',
        'name': (title or event or '').strip(),
        'moves': moves,
        'result': result.strip(),
        'tags': {'type': '残局' if start != INITIAL_FLAT else '全局',
                 'origin': 'xqdao', 'event': event, 'round': rnd,
                 'url': url, 'first': first},
        'weight': 1,
    }
    if start != INITIAL_FLAT:
        line['start'] = start
    return line, None


def list_all_items(max_pages=0):
    """顺序翻页 /gupu/N/ 直到无新增条目；返回 [(path, title), ...]。

    注意：分页链接不可靠（首页链接列表曾漏掉含 1.4 万条的第 2 页），
    直接按序号翻到底。
    """
    seen = {}
    n = 0
    while True:
        n += 1
        if max_pages and n > max_pages:
            break
        url = LIST_URL if n == 1 else f'{LIST_URL}{n}/'
        try:
            text = fetch(url)
        except Exception:
            if n == 1:
                raise
            break  # 页码不存在
        new = 0
        for path, title in ITEM_RE.findall(text):
            if path not in seen:
                seen[path] = title
                new += 1
        print(f'  {url} -> 累计 {len(seen)} 条（新增 {new}）')
        if new == 0 and n > 1:
            break
        time.sleep(0.3)
    return list(seen.items())


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--out', default=os.path.join(ROOT, 'data',
                                                  'classic_endgame.json'))
    ap.add_argument('--max-pages', type=int, default=0)
    ap.add_argument('--max-games', type=int, default=0)
    ap.add_argument('--workers', type=int, default=4)
    ap.add_argument('--dry-run', action='store_true')
    args = ap.parse_args()

    items = list_all_items(args.max_pages)
    if args.max_games:
        items = items[:args.max_games]
    urls = [('https://www.xqdao.com' + p, t) for p, t in items]
    print(f'待爬取: {len(urls)} 局 (workers={args.workers})')

    good, bad = [], []
    # 阶段 1：并行抓页（网络 IO，线程安全）
    print('抓取页面...')
    pages = []
    with cf.ThreadPoolExecutor(args.workers) as pool:
        for i, (url, text, err) in enumerate(
                pool.map(fetch_page, [u for u, _ in urls]), 1):
            if err:
                bad.append({'url': url, 'error': err})
            else:
                pages.append((url, text))
            if i % 1000 == 0:
                print(f'  抓取 {i}/{len(urls)}')

    # 阶段 2：主线程串行解析（共享引擎，不可并发）
    good = []
    for i, (url, text) in enumerate(pages, 1):
        line, err = parse_game(url, text)
        if err:
            bad.append(err)
        else:
            good.append(line)
        if i % 500 == 0:
            print(f'  解析 {i}/{len(pages)}，成功 {len(good)} / 失败 {len(bad)}')

    print(f'成功 {len(good)} 局 / 失败 {len(bad)} 局')
    if bad:
        report = os.path.splitext(args.out)[0] + '_errors.json'
        with open(report, 'w', encoding='utf-8') as f:
            json.dump(bad, f, ensure_ascii=False, indent=2)
        print('失败明细:', report)
        for e in bad[:10]:
            print('  [FAIL]', e)
    if args.dry_run or not good:
        return

    # 合并进目标库（已有则按 moves+start 去重）
    book = ClassicBook(path=args.out) if os.path.exists(args.out) \
        else ClassicBook()
    known = {tuple(l['moves']) + (l.get('start', ''),) for l in book.lines}
    added = 0
    for line in good:
        key = tuple(line['moves']) + (line.get('start', ''),)
        if key in known:
            continue
        known.add(key)
        item = {'source': line['source'], 'name': line['name'],
                'moves': line['moves'], 'result': line['result'],
                'tags': line['tags'], 'weight': line['weight']}
        if line.get('start'):
            item['start'] = line['start']
        book.lines.append(item)
        added += 1
    if added:
        book._rebuild()  # 批量追加后统一重建索引
    book.meta = dict(book.meta, sources=['象棋道(xqdao.com) 古谱残局/排局'],
                     game_count=len(book.lines))
    book.save(args.out)
    print(f'新增 {added} 局 -> {args.out}')
    print(json.dumps(book.get_stats(), ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
