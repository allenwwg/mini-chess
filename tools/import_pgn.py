#!/usr/bin/env python3
"""把 CCPD（Chinese-Chess-Practical-Dataset）大师对局 PGN 导入路线库。

CCPD PGN 特征（已用样本核实）：
  - 文件为 Big5 编码（个别 GBK），UTF-8 读取会乱码
  - 标准 PGN header（Event/Date/Red/Black/Result/FEN）
  - 着法为中文文字记谱，红方传统汉字（車馬砲），黑方常带全角数字（馬８進７）
  - FEN 为 XQ-UCI 约定：n=黑马/N=红马，首个 rank 段为黑方底线（引擎 row 9）

用法:
    python tools/import_pgn.py --max-games 200 --dry-run
    python tools/import_pgn.py --workers 4
    python tools/import_pgn.py --dir data/CCPD/Dataset/對局/大師對局/以棋手分類
"""
import argparse
import hashlib
import io
import json
import os
import re
import sys
from contextlib import redirect_stdout

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from cn_notation import cn_to_move, extract_moves  # noqa: E402
from classic_book import ClassicBook, INITIAL_FLAT  # noqa: E402
from mini_chess import ChineseChess  # noqa: E402
from pro_opening_book import ProOpeningBook  # noqa: E402

DEFAULT_DIR = os.path.join(ROOT, 'data', 'CCPD', 'Dataset', '對局', '大師對局',
                           '以棋手分類')
DEFAULT_OUT = os.path.join(ROOT, 'data', 'master_book.json')

_HEADER_RE = re.compile(r'\[(\w+)\s+"([^"]*)"\]')
_VARIATION_RE = re.compile(r'\([^()]*\)')
_COMMENT_RE = re.compile(r'\{[^}]*\}')
_FEN_MAP = str.maketrans({'n': 'h', 'N': 'H'})
_RESULT_CN = {'1-0': '红胜', '0-1': '黑胜', '1/2-1/2': '和'}

_ENGINE = None


def decode_file(path):
    raw = open(path, 'rb').read()
    for enc in ('big5', 'gbk', 'utf-8'):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode('utf-8', 'replace')


def fen_to_board(fen):
    """XQ-UCI FEN -> 引擎棋盘（row 0 = 红方底线）；失败返回 None。"""
    parts = fen.split()
    segs = parts[0].split('/')
    if len(segs) != 10:
        return None
    board = []
    for seg in reversed(segs):  # seg[9] = 红方底线 = row 0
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


def parse_pgn(text):
    """返回 (headers, 中文着法序列)。只取主线，剥掉注释与变着。"""
    headers = dict(_HEADER_RE.findall(text))
    last = -1
    for m in _HEADER_RE.finditer(text):
        last = m.end()
    body = text[last:]
    body = _COMMENT_RE.sub(' ', body)
    prev = None
    while prev != body:
        prev = body
        body = _VARIATION_RE.sub(' ', body)
    body = re.sub(r'\d+\.+', ' ', body)
    body = re.sub(r'1-0|0-1|1/2-1/2|\*', ' ', body)
    return headers, extract_moves(body)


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
    """init_board 不清 move_history/轮次，这里补齐复位。"""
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


def convert_file(path):
    """转换单个 PGN。返回 (line_dict|None, error|None, 着法数)。"""
    try:
        text = decode_file(path)
    except Exception as exc:
        return None, {'path': path, 'error': f'decode: {exc}'}, 0
    headers, tokens = parse_pgn(text)
    if not tokens:
        return None, {'path': path, 'error': 'no moves'}, 0

    board, player = None, 'red'
    fen = headers.get('FEN', '')
    if fen:
        try:
            b = fen_to_board(fen)
            if b is not None:
                board = b
                player = 'black' if fen.split()[1] == 'b' else 'red'
        except (IndexError, ValueError):
            board = None

    g = _get_engine()
    _reset_engine(g, board, player)
    ucis = []
    for idx, cn in enumerate(tokens, 1):
        mv = cn_to_move(g.board, cn, g.get_all_legal_moves())
        if mv is None:
            return None, {'path': path, 'ply': idx, 'move': cn,
                          'converted': len(ucis), 'last': ucis[-3:],
                          'board': ''.join(''.join(r) for r in g.board)}, \
                len(tokens)
        ucis.append(ProOpeningBook.engine_to_uci(mv))
        g.make_move(*mv, track_check=False)

    name = ' '.join(x for x in (headers.get('Red', ''), 'vs',
                                headers.get('Black', ''),
                                headers.get('Event', ''), headers.get('Date', ''))
                    if x)
    line = {
        'source': 'CCPD大师对局',
        'name': name,
        'moves': ucis,
        'result': _RESULT_CN.get(headers.get('Result', ''), ''),
        'tags': {'type': '全局', 'origin': 'CCPD-PGN'},
        'weight': 1,
    }
    if board is not None and ''.join(''.join(r) for r in board) != INITIAL_FLAT:
        line['start'] = ''.join(''.join(r) for r in board)
    return line, None, len(tokens)


def merge_into_book(good, out_path):
    book = ClassicBook(path=out_path)
    old_lines = list(book.lines)
    # 旧路线若是某条新整局的前缀，用更长的新局替换
    new_moves = [tuple(l['moves']) for l in good]
    old_lengths = {len(l['moves']) for l in old_lines}
    prefix_sets = {L: {nm[:L] for nm in new_moves if len(nm) >= L}
                   for L in old_lengths}
    keep = [l for l in old_lines
            if tuple(l['moves']) not in prefix_sets.get(len(l['moves']), ())]
    added, added_set = 0, set()
    for line in good:
        mv_t = tuple(line['moves'])
        if mv_t in added_set:
            continue  # 新批次内部重复（同谱不同文件）
        added_set.add(mv_t)
        line['id'] = 'g_' + hashlib.md5(' '.join(line['moves']).encode()).hexdigest()[:12]
        keep.append(line)
        added += 1
    book.lines = keep
    book._rebuild()
    book.meta = dict(book.meta, sources=['东萍开局树', 'CCPD(PGN,Big5)'])
    book.save(out_path)
    return book, added


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--dir', default=DEFAULT_DIR)
    ap.add_argument('--out', default=DEFAULT_OUT)
    ap.add_argument('--dry-run', action='store_true')
    ap.add_argument('--max-games', type=int, default=0)
    ap.add_argument('--workers', type=int, default=1)
    args = ap.parse_args()

    files = []
    for root, _dirs, fs in os.walk(args.dir):
        for f in sorted(fs):
            if f.endswith('.pgn'):
                files.append(os.path.join(root, f))
    files.sort()
    if args.max_games:
        files = files[:args.max_games]
    print(f'待导入: {len(files)} 局 (workers={args.workers})')

    if args.workers > 1:
        from multiprocessing import Pool
        with Pool(args.workers) as pool:
            results = pool.map(convert_file, files, chunksize=64)
    else:
        results = [convert_file(p) for p in files]

    good, bad = [], []
    for (line, err, _n), path in zip(results, files):
        if err:
            bad.append(err)
        else:
            good.append(line)
    ok_moves = sum(len(l['moves']) for l in good)
    print(f'转换成功 {len(good)} 局 / 失败 {len(bad)} 局 / 共 {ok_moves} 手')
    if bad:
        for e in bad[:20]:
            print('  [FAIL]', e)
        report = os.path.splitext(args.out)[0] + '_pgn_errors.json'
        with open(report, 'w', encoding='utf-8') as f:
            json.dump(bad, f, ensure_ascii=False, indent=2)
        print('失败明细:', report)

    if args.dry_run or not good:
        return
    book, added = merge_into_book(good, args.out)
    print(f'新增 {added} 局 -> {args.out}')
    print(json.dumps(book.get_stats(), ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
