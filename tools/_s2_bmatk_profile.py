"""Profile bmatk per-node hotspots with instance-level wrappers.

Cython internals are invisible to cProfile; this wraps the Python-visible hot
methods on one instance and records inclusive call counts/time. Wrapper
overhead (~0.2-0.4us/call) is unavoidable, so treat numbers as ranking, not
absolute truth. Read-only: no production files changed.
"""
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'tools'))
sys.path.insert(0, os.path.join(ROOT, 'exp_bb', 's2'))

import _bb_common as C
import mini_chess_cy_s2_bmatk as A

INF = 10 ** 9
METHODS = (
    '_legal_moves_packed', 'get_piece_moves', 'get_all_legal_moves',
    'evaluate_board', '_build_attack_masks', 'attacks_to',
    'is_in_check', 'order_moves', 'probe_tt', 'store_tt_entry',
    'make_move', 'undo_move',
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


def profile(g, spec, depth):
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


def main():
    specs = dict(C.gen_positions())
    for pid in ('P00', 'P02', 'P03'):
        g = A.ChineseChess()
        v, nodes, wall, counts, totals = profile(g, specs[pid], 4)
        print('%s d4 value=%s nodes=%d wall=%.3fs nps=%.0f'
              % (pid, v, nodes, wall, nodes / wall if wall else 0))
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
        g = A.ChineseChess()
        C.prepare(g, specs[pid])
        n = 5000
        t0 = time.perf_counter()
        for _ in range(n):
            g._legal_moves_packed()
        lm = (time.perf_counter() - t0) / n * 1e6
        t0 = time.perf_counter()
        for _ in range(n):
            g.evaluate_board()
        ev = (time.perf_counter() - t0) / n * 1e6
        t0 = time.perf_counter()
        for _ in range(n):
            g._build_attack_masks()
        am = (time.perf_counter() - t0) / n * 1e6
        t0 = time.perf_counter()
        for _ in range(n):
            g.get_capture_moves()
        cap = (time.perf_counter() - t0) / n * 1e6
        print('%s legal=%.2fus eval=%.2fus atk_mask=%.2fus capture_moves=%.2fus'
              % (pid, lm, ev, am, cap))


if __name__ == '__main__':
    main()
