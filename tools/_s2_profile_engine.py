"""Profile an S2 Cython engine per-node hotspots (wrapper + direct micro).

Cython internals are invisible to cProfile; this wraps the Python-visible hot
methods on one instance and records inclusive call counts/time. Wrapper
overhead (~0.2-0.4us/call) is unavoidable, so use the direct micro section for
absolute per-call cost and the wrapper section for relative call frequency.

Usage:
  python tools/_s2_profile_engine.py --module mini_chess_cy_s2_caponly
"""
import os
import sys
import time
import argparse
import importlib

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'tools'))
sys.path.insert(0, os.path.join(ROOT, 'exp_bb', 's2'))

import _bb_common as C

INF = 10 ** 9
METHODS = (
    '_legal_moves_packed', 'get_piece_moves', 'get_all_legal_moves',
    'get_capture_moves', 'evaluate_board', '_build_attack_masks',
    'attacks_to', 'is_in_check', 'order_moves', 'probe_tt',
    'store_tt_entry', 'make_move', 'undo_move',
)


def reset_search(g):
    g.transposition_table = {}
    g.killer_moves = [[None, None] for _ in range(g.max_ply)]
    g.history_table = {}
    g.search_generation = 0
    g.nodes_searched = 0
    g.thinking_time = 300
    g._effective_time_limit = 300
    g.stop_requested = False


def profile(cls, spec, depth):
    g = cls()
    C.prepare(g, spec)
    for flag in ('use_opening_book', 'use_pro_book', 'use_endgame_book'):
        setattr(g, flag, False)
    reset_search(g)
    counts = {name: 0 for name in METHODS}
    totals = {name: 0.0 for name in METHODS}
    for name in METHODS:
        orig = getattr(g, name)
        def make_wrapper(fn, key):
            def wrapped(*a, **kw):
                t0 = time.perf_counter()
                r = fn(*a, **kw)
                totals[key] += time.perf_counter() - t0
                counts[key] += 1
                return r
            return wrapped
        setattr(g, name, make_wrapper(orig, name))
    t0 = time.time()
    w0 = time.perf_counter()
    v = g.alpha_beta_search(depth, -INF, INF, g.current_player == 'red', t0)
    wall = time.perf_counter() - w0
    return v, int(g.nodes_searched), wall, counts, totals


def micro(cls, spec, n=5000):
    g = cls()
    C.prepare(g, spec)
    for flag in ('use_opening_book', 'use_pro_book', 'use_endgame_book'):
        setattr(g, flag, False)
    out = {}
    mv = g.get_all_legal_moves()[0]
    def make_undo():
        cap = g.make_move(*mv, track_check=False)
        g.undo_move(*mv, cap)
    calls = (
        ('legal', lambda: g._legal_moves_packed()),
        ('eval', lambda: g.evaluate_board()),
        ('atk_mask', lambda: g._build_attack_masks()),
        ('capture', lambda: g.get_capture_moves()),
        ('in_check', lambda: g.is_in_check(g.current_player)),
        ('make_undo', make_undo),
        ('piece_moves', lambda: g.get_piece_moves(0, 0)),
    )
    for name, fn in calls:
        t0 = time.perf_counter()
        for _ in range(n):
            fn()
        out[name] = (time.perf_counter() - t0) / n * 1e6

    masks = g._build_attack_masks()
    subterms = (
        ('t_king', lambda: g.evaluate_king_safety('red')),
        ('t_center', lambda: g.evaluate_center_control(masks)),
        ('t_threats', lambda: g.evaluate_threats(masks)),
        ('t_rookpos', lambda: g.evaluate_rook_positioning()),
        ('t_connrook', lambda: g.evaluate_connected_rooks()),
        ('t_pawnadv', lambda: g.evaluate_passed_pawns()),
        ('t_coord', lambda: g.evaluate_piece_coordination()),
        ('t_pawnstruct', lambda: g.evaluate_pawn_structure()),
    )
    for name, fn in subterms:
        t0 = time.perf_counter()
        for _ in range(n):
            fn()
        out[name] = (time.perf_counter() - t0) / n * 1e6
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--module', default='mini_chess_cy_s2_caponly')
    ap.add_argument('--depth', type=int, default=4)
    args = ap.parse_args()
    mod = importlib.import_module(args.module)
    cls = mod.ChineseChess
    specs = dict(C.gen_positions())
    print('module=%s depth=%d' % (args.module, args.depth))
    for pid in ('P00', 'P02', 'P03'):
        v, nodes, wall, counts, totals = profile(cls, specs[pid], args.depth)
        print('%s d%d value=%s nodes=%d wall=%.3fs nps=%.0f'
              % (pid, args.depth, v, nodes, wall, nodes / wall if wall else 0))
        rows = []
        for name in METHODS:
            if counts[name]:
                rows.append((totals[name], name, counts[name],
                             totals[name] / counts[name] * 1e6,
                             totals[name] / wall * 100))
        for total, name, cnt, us, pct in sorted(rows, reverse=True):
            print('  %-22s cnt=%6d  %8.2f us/call  %6.1f%% wall'
                  % (name, cnt, us, pct))

    print('--- direct micro (no wrappers) ---')
    for pid in ('P00', 'P02', 'P03'):
        m = micro(cls, specs[pid])
        print('%s legal=%.2fus eval=%.2fus atk_mask=%.2fus capture=%.2fus '
              'in_check=%.2fus make_undo=%.2fus piece_moves=%.2fus'
              % (pid, m['legal'], m['eval'], m['atk_mask'], m['capture'],
                 m['in_check'], m['make_undo'], m['piece_moves']))
        print('  eval subterms: king=%.2f center=%.2f threats=%.2f rookpos=%.2f '
              'connrook=%.2f pawnadv=%.2f coord=%.2f pawnstruct=%.2f'
              % tuple(m[k] for k in ('t_king', 't_center', 't_threats', 't_rookpos',
                                     't_connrook', 't_pawnadv', 't_coord',
                                     't_pawnstruct')))


if __name__ == '__main__':
    main()
