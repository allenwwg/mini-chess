#!/usr/bin/env python3
"""隔离 A/B：同一份 mini_chess，只切「是否叠加大师对局路线库」一个变量。

BASE = 生产默认（职业开局库 pro_book）
NEW  = BASE + 东萍大师对局路线库（classic_book，优先于 pro_book）

两侧共用同一个 ChineseChess 类、同一裁判、同一着法历史；分先对弈。
支持等时间（实战强度）与等深度（算法质量）两种口径。

用法:
    python tools/ab_opening_book.py --mode time  --games 20 --movetime 200
    python tools/ab_opening_book.py --mode depth --games 20 --depth 3
    python tools/ab_opening_book.py --mode both --games 12 --movetime 200 --depth 3
"""
import argparse
import json
import math
import os
import random
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import mini_chess as mc  # noqa: E402
import pro_opening_book as pb  # noqa: E402
import classic_book as cbk  # noqa: E402
from classic_book import ClassicBook  # noqa: E402

DEFAULT_MASTER = os.path.join(ROOT, 'data', 'master_book.json')


def make_engine(with_master, master_path, mode, depth=3):
    """同代码双实例，唯一差异是是否加载并启用大师路线库。"""
    g = mc.ChineseChess()
    # 生产默认：职业库 + 手写兜底 + 本地残局库，两侧完全一致
    g.use_pro_book = True
    g.use_opening_book = True
    g.use_endgame_book = False  # 残局库查询在长局中放大方差，两侧同关
    g.use_classic_book = False
    if with_master:
        book = ClassicBook(path=master_path)
        if not book.loaded:
            raise RuntimeError(f'大师路线库加载失败: {master_path}')
        g.classic_book = book
        g.use_classic_book = True
    if mode == 'depth':
        g.search_depth = depth
    return g


def make_arbiter():
    """纯裁判：所有书库关闭，只负责合法性/终局判定。"""
    g = mc.ChineseChess()
    g.use_pro_book = False
    g.use_opening_book = False
    g.use_classic_book = False
    g.use_endgame_book = False
    return g


def move_to_iccs(m):
    return f"{chr(ord('a') + m[1])}{m[0]}{chr(ord('a') + m[3])}{m[2]}"


def adjudicate(g):
    vals = {'K': 0, 'A': 2, 'B': 2, 'H': 4, 'C': 4.5, 'R': 9, 'P': 1}
    red = black = 0.0
    for row in g.board:
        for p in row:
            if p == '.':
                continue
            v = vals.get(p.upper(), 0)
            if p.isupper():
                red += v
            else:
                black += v
    if red > black + 1:
        return 'red'
    if black > red + 1:
        return 'black'
    return 'draw'


def sync_and_search(eng, arb, mode, movetime_ms, depth, book_stats):
    """把裁判局面与真实走子历史同步到引擎，再取着。

    ⚠️ move_history 必须同步为真实历史：开局库按着法前缀查，
    传空历史会让双方每步都取同一首着，路线库形同虚设。
    """
    eng.board = [row[:] for row in arb.board]
    eng.current_player = arb.current_player
    eng.move_history = list(arb.move_history)
    eng.position_history = []
    eng.check_history = []
    eng.stop_requested = False
    eng.transposition_table.clear()
    eng.killer_moves = [[None, None] for _ in range(eng.max_ply)]
    eng.history_table = {}
    eng.thinking_time = movetime_ms / 1000.0 if mode == 'time' else 60.0
    mv = eng.iterative_deepening_search()
    src = (eng.last_search_stats or {}).get('source', '?')
    book_stats[src] = book_stats.get(src, 0) + 1
    return mv


def play_one(engines, mode, movetime_ms, depth, max_plies):
    arb = make_arbiter()
    moves = []
    bs = {'red': {}, 'black': {}}
    while True:
        w = arb.winner
        if w is not None:
            if w == 'draw':
                reason = 'draw60' if arb.is_draw_by_60_moves() else 'repetition'
            else:
                reason = 'checkmate' if (arb.is_checkmate('red') or arb.is_checkmate('black')) \
                    else 'long_check'
            return w, reason, moves, bs
        if len(moves) >= max_plies:
            return adjudicate(arb), 'ply_limit', moves, bs
        side = arb.current_player
        legal = arb.get_all_legal_moves()
        if not legal:
            return ('black' if side == 'red' else 'red'), 'no_moves', moves, bs
        mv = sync_and_search(engines[side], arb, mode, movetime_ms, depth, bs[side])
        if mv is None or mv not in legal:
            return ('black' if side == 'red' else 'red'), f'illegal({mv})', moves, bs
        arb.make_move(*mv)
        moves.append(move_to_iccs(mv))


def wilson_interval(p, n, z=1.96):
    """得分率 p 的 Wilson 95% 区间（n>0）。"""
    if n == 0:
        return (0.0, 0.0)
    den = 1 + z * z / n
    center = (p + z * z / (2 * n)) / den
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return (max(0.0, center - half), min(1.0, center + half))


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--mode', choices=['time', 'depth', 'both'], default='time')
    ap.add_argument('--games', type=int, default=20, help='每种口径的局数')
    ap.add_argument('--movetime', type=int, default=200, help='每步毫秒（等时间）')
    ap.add_argument('--depth', type=int, default=3, help='固定搜索深度（等深度）')
    ap.add_argument('--max-plies', type=int, default=140)
    ap.add_argument('--master', default=DEFAULT_MASTER)
    ap.add_argument('--seed', type=int, default=7)
    ap.add_argument('--seeded-books', action='store_true',
                    help='用按局号播种的 random.Random 替换书库 SystemRandom，提高可复现性')
    ap.add_argument('--out', default='data/ab_opening_book.json')
    args = ap.parse_args()

    modes = ['time', 'depth'] if args.mode == 'both' else [args.mode]
    report = {'config': vars(args), 'modes': {}}

    for mode in modes:
        new_w = base_w = draws = 0
        results = []
        book_sources = {'NEW': {}, 'BASE': {}}
        t0 = time.time()
        for i in range(args.games):
            if args.seeded_books:
                rng = random.Random(args.seed + i * 101)
                pb._SRNG = cbk._SRNG = rng
            new_red = (i % 2 == 0)
            engines = ({'red': make_engine(True, args.master, mode, args.depth),
                        'black': make_engine(False, args.master, mode, args.depth)}
                       if new_red else
                       {'red': make_engine(False, args.master, mode, args.depth),
                        'black': make_engine(True, args.master, mode, args.depth)})
            winner, reason, moves, bs = play_one(
                engines, mode, args.movetime, args.depth, args.max_plies)
            new_side = 'red' if new_red else 'black'
            base_side = 'black' if new_red else 'red'
            for group, side in (('NEW', new_side), ('BASE', base_side)):
                for src, n in bs[side].items():
                    book_sources[group][src] = book_sources[group].get(src, 0) + n
            if winner == 'draw':
                outcome, draws = 'draw', draws + 1
            elif winner == new_side:
                outcome, new_w = 'NEW', new_w + 1
            else:
                outcome, base_w = 'BASE', base_w + 1
            print(f'[{mode}] 第{i+1:2d}局 NEW执{"红" if new_red else "黑"}: '
                  f'{outcome} ({reason}, {len(moves)}步)', flush=True)
            results.append({'game': i + 1, 'new_red': new_red, 'outcome': outcome,
                            'reason': reason, 'plies': len(moves)})

        n = len(results)
        pts = (new_w + 0.5 * draws) / n if n else 0.0
        lo, hi = wilson_interval(pts, n)
        print(f'\n[{mode}] A/B({n}局): NEW {new_w} 胜 / {draws} 和 / BASE {base_w} 胜')
        print(f'[{mode}] NEW得分率 {pts * 100:.1f}%  95%CI [{lo * 100:.1f}, {hi * 100:.1f}]%  '
              f'用时 {time.time() - t0:.0f}s')
        print(f'[{mode}] 着法来源 NEW: {book_sources["NEW"]}  BASE: {book_sources["BASE"]}\n')
        report['modes'][mode] = {
            'score': {'NEW': new_w, 'BASE': base_w, 'draw': draws},
            'score_rate': pts, 'ci95': [lo, hi],
            'book_sources': book_sources, 'games': results,
        }

    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    with open(args.out, 'w', encoding='utf-8') as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    print('明细:', args.out)


if __name__ == '__main__':
    main()
