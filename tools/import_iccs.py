#!/usr/bin/env python3
"""把 ICCS 格式的 .pgns 棋谱文件导入 data/master_games.json（学习页扩展库）。

数据源（CGLemon/chinese-chess-PGN，均已剔除含非法着的棋谱）：
  - WXF-41743games.pgns   世界象棋联合会 41,743 局  -> source=世界象棋联合会
  - dpxq-99813games.pgns  东萍棋谱仓库 99,813 局   -> source=东萍棋谱仓库

格式：PGN 风格头标签 + ICCS 着法（`H2-E2`，文件字母 A-I + 行号 0-9，
0=红方底线）。ICCS 小写后即 classic_book 的 UCI（'h2e2'），坐标完全一致。
导入时逐手用引擎验证合法性；与 classic_book.json 及批内按 (start,着法串)
去重（md5 键）。

用法:
    python tools/import_iccs.py --dry-run --workers 8
    python tools/import_iccs.py --workers 16
    python tools/import_iccs.py --files data/external/wxf/... --max-games 500
"""
import argparse
import hashlib
import io
import json
import os
import re
import sys
import time
from contextlib import redirect_stdout

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from classic_book import INITIAL_FLAT  # noqa: E402
from mini_chess import ChineseChess  # noqa: E402
from pro_opening_book import ProOpeningBook  # noqa: E402

DEFAULT_FILES = [
    (os.path.join(ROOT, 'data', 'external', 'wxf',
                  'World-XiangQi-Federation', 'ICCS',
                  'WXF-41743games.pgns'), '世界象棋联合会'),
    (os.path.join(ROOT, 'data', 'external', 'dpxq',
                  '棋譜倉庫', 'ICCS', 'dpxq-99813games.pgns'), '东萍棋谱仓库'),
]
DEFAULT_OUT = os.path.join(ROOT, 'data', 'master_games.json')
DEDUP_BOOK = os.path.join(ROOT, 'data', 'classic_book.json')

_HEADER_RE = re.compile(r'\[(\w+)\s+"([^"]*)"\]')
_GAME_SPLIT_RE = re.compile(r'(?m)^(?=\[Game\b)')
_MOVE_RE = re.compile(r'\b([A-Ia-i][0-9])-([A-Ia-i][0-9])\b')
_VARIATION_RE = re.compile(r'\([^()]*\)')
_COMMENT_RE = re.compile(r'\{[^}]*\}')
_FEN_MAP = str.maketrans({'n': 'h', 'N': 'H'})
_RESULT_CN = {'1-0': '红胜', '0-1': '黑胜', '1/2-1/2': '和'}

_ENGINE = None


def _get_engine():
    global _ENGINE
    if _ENGINE is None:
        with redirect_stdout(io.StringIO()):
            _ENGINE = ChineseChess()
        for attr in ('use_pro_book', 'use_opening_book', 'use_classic_book',
                     'use_endgame_book'):
            setattr(_ENGINE, attr, False)
    return _ENGINE


def _reset_engine(g, board, player):
    g.init_board()
    if board is not None:
        for r in range(10):
            g.board[r] = list(board[r])
        g.recalc_zobrist()
    g.move_history = []
    g.current_player = player
    g.last_move = None
    g.resigned_loser = None
    g.halfmove_clock = 0


def fen_to_board(fen):
    """XQ-UCI FEN -> 引擎棋盘（row 0 = 红方底线）；失败返回 None。"""
    try:
        segs = fen.split()[0].split('/')
    except IndexError:
        return None
    if len(segs) != 10:
        return None
    board = []
    for seg in reversed(segs):
        row = []
        for ch in seg:
            if ch.isdigit():
                row.extend(['.'] * int(ch))
            else:
                row.append(ch.translate(_FEN_MAP))
        if len(row) != 9:
            return None
        board.append(row)
    return board


def split_games(text):
    """按 [Game 头切分；返回块列表（含头标签的原文）。"""
    return [b for b in _GAME_SPLIT_RE.split(text) if b.strip()]


def parse_block(block):
    """返回 (headers, body)。body 已剥注释与变着。"""
    headers = dict(_HEADER_RE.findall(block))
    last = -1
    for m in _HEADER_RE.finditer(block):
        last = m.end()
    body = block[last:]
    body = _COMMENT_RE.sub(' ', body)
    prev = None
    while prev != body:
        prev = body
        body = _VARIATION_RE.sub(' ', body)
    return headers, body


def move_tokens(body):
    return [a.lower() + b.lower() for a, b in _MOVE_RE.findall(body)]


def convert(block, source):
    """转换单局。返回 (line|None, err|None)。"""
    headers, body = parse_block(block)
    toks = move_tokens(body)
    if not toks:
        return None, {'error': 'no moves', 'event': headers.get('Event', '')}

    board, player = None, 'red'
    fen = headers.get('FEN', '')
    if fen:
        b = fen_to_board(fen)
        if b is None:
            return None, {'error': 'bad fen', 'fen': fen[:40]}
        side = fen.split()[1] if len(fen.split()) > 1 else 'w'
        board, player = b, ('black' if side == 'b' else 'red')

    g = _get_engine()
    _reset_engine(g, board, player)
    legal = g.get_all_legal_moves()
    legal_set = {tuple(m[:4]) for m in legal}
    ucis = []
    for idx, uci in enumerate(toks, 1):
        try:
            mv = ProOpeningBook.uci_to_engine(uci)
        except (IndexError, ValueError):
            return None, {'error': f'bad uci {uci}', 'ply': idx}
        if tuple(mv) not in legal_set:
            return None, {'error': f'illegal {uci}', 'ply': idx,
                          'red': headers.get('Red', ''),
                          'event': headers.get('Event', '')}
        ucis.append(uci)
        g.make_move(*mv, track_check=False)
        legal_set = {tuple(m[:4]) for m in g.get_all_legal_moves()}

    red = headers.get('Red', '') or '红'
    black = headers.get('Black', '') or '黑'
    name = f'{red} vs {black}'
    event = headers.get('Event', '')
    if event and event != '-':
        name += f' · {event}'
    line = {
        'source': source,
        'name': name,
        'moves': ucis,
        'result': _RESULT_CN.get(headers.get('Result', ''), ''),
        'tags': {'type': '全局', 'origin': 'ICCS-pgns'},
        'weight': 1,
    }
    if event and event != '-':
        line['tags']['event'] = event
    date = headers.get('Date', '')
    if date and date != '-':
        line['tags']['date'] = date
    start = None
    if board is not None:
        flat = ''.join(''.join(r) for r in board)
        if flat != INITIAL_FLAT:
            start = flat
            line['start'] = start
    return line, None


def _dedup_key(line):
    start = line.get('start', '')
    h = hashlib.md5()
    h.update(start.encode())
    h.update(b'\x00')
    h.update(' '.join(line['moves']).encode())
    return h.hexdigest()


def load_existing_keys(path):
    keys = set()
    if not os.path.exists(path):
        return keys
    try:
        with open(path, 'r', encoding='utf-8') as f:
            data = json.load(f)
        lines = data.get('lines', []) if isinstance(data, dict) else data
        for l in lines:
            if isinstance(l, dict) and l.get('moves'):
                keys.add(_dedup_key(l))
    except Exception as exc:
        print(f'[warn] 读取去重库失败: {exc}')
    return keys


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--files', default='',
                    help='冒号分隔 path=source 列表；缺省用内置两源')
    ap.add_argument('--out', default=DEFAULT_OUT)
    ap.add_argument('--dedup-book', default=DEDUP_BOOK)
    ap.add_argument('--workers', type=int, default=8)
    ap.add_argument('--max-games', type=int, default=0)
    ap.add_argument('--dry-run', action='store_true')
    args = ap.parse_args()

    if args.files:
        file_specs = []
        for spec in args.files.split(':'):
            p, _, s = spec.partition('=')
            file_specs.append((p, s or os.path.basename(p)))
    else:
        file_specs = [(p, s) for p, s in DEFAULT_FILES if os.path.exists(p)]
        missing = [s for p, s in DEFAULT_FILES if not os.path.exists(p)]
        for m in missing:
            print(f'[warn] 缺文件，跳过: {m}')
    if not file_specs:
        print('没有可导入的文件')
        return 1

    blocks = []  # (block_text, source)
    for path, source in file_specs:
        raw = open(path, 'rb').read()
        try:
            text = raw.decode('utf-8')
        except UnicodeDecodeError:
            text = raw.decode('gb18030', 'replace')
        gs = split_games(text)
        print(f'{os.path.basename(path)}: {len(gs)} 局 (source={source})')
        blocks.extend((b, source) for b in gs)
    if args.max_games:
        blocks = blocks[:args.max_games]
    print(f'共 {len(blocks)} 局待处理, workers={args.workers}')

    t0 = time.time()
    existing = load_existing_keys(args.dedup_book)
    print(f'classic_book 去重键: {len(existing)}')

    if args.workers > 1:
        from multiprocessing import Pool
        with Pool(args.workers) as pool:
            results = pool.starmap(
                convert, [(b, s) for b, s in blocks], chunksize=256)
    else:
        results = [convert(b, s) for b, s in blocks]

    good, bad, seen = [], [], set(existing)
    for (line, err), (b, source) in zip(results, blocks):
        if err is not None:
            err['source'] = source
            bad.append(err)
            continue
        k = _dedup_key(line)
        if k in seen:
            continue
        seen.add(k)
        line['id'] = 'm_' + k[:12]
        good.append(line)

    dt = time.time() - t0
    ok_moves = sum(len(l['moves']) for l in good)
    print(f'耗时 {dt:.0f}s | 合法新谱 {len(good)} / 重复 {len(results) - len(good) - len(bad)}'
          f' / 非法 {len(bad)} | 共 {ok_moves} 手')
    by_src = {}
    for l in good:
        by_src[l['source']] = by_src.get(l['source'], 0) + 1
    for s, n in sorted(by_src.items()):
        print(f'  {s}: {n}')
    if bad:
        from collections import Counter
        kinds = Counter(e['error'].split()[0] if ' ' in e['error'] else e['error']
                        for e in bad)
        print('  非法原因:', dict(kinds.most_common(8)))
        for e in bad[:10]:
            print('   [FAIL]', e)

    if args.dry_run:
        print('(dry-run，不写文件)')
        return 0
    if not good:
        return 1

    payload = {
        'meta': {
            'version': 1,
            'generated': time.strftime('%Y-%m-%d %H:%M:%S'),
            'note': '学习页扩展库：WXF 世界象棋联合会 + 东萍棋谱仓库（ICCS，引擎逐手验证）',
            'sources': {s: n for s, n in by_src.items()},
        },
        'lines': good,
    }
    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    with open(args.out, 'w', encoding='utf-8') as f:
        json.dump(payload, f, ensure_ascii=False)
    print(f'已写入 {args.out} ({os.path.getsize(args.out) / 1e6:.1f} MB)')
    return 0


if __name__ == '__main__':
    sys.exit(main())
