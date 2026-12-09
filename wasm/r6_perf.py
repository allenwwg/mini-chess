import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, 'engines', 's2'))

from mini_chess import ChineseChess as PY
from mini_chess_cy import ChineseChess as CY
from mini_chess_cy_s2_r6 import ChineseChess as R6


def fresh(cls):
    g = cls()
    g.use_opening_book = False
    g.use_pro_book = False
    g.use_endgame_book = False
    return g


def perft(g, depth):
    if depth == 0:
        return 1
    moves = g.get_all_legal_moves()
    if depth == 1:
        return len(moves)
    total = 0
    for m in moves:
        cap = g.make_move(m[0], m[1], m[2], m[3], track_check=False)
        total += perft(g, depth - 1)
        g.undo_move(m[0], m[1], m[2], m[3], cap)
    return total


for name, cls in (('PY', PY), ('CY', CY), ('R6', R6)):
    g = fresh(cls)
    t = time.time()
    n = perft(g, 4)
    dt = time.time() - t
    print('PERFT %s d4 nodes=%d sec=%.3f mnps=%.2f' % (name, n, dt, n / dt / 1e6))

for name, cls in (('PY', PY), ('R6', R6)):
    g = fresh(cls)
    g.search_depth = 8
    g.thinking_time = 5.0
    g.use_full_time_budget = True
    t = time.time()
    mv = g.iterative_deepening_search_single()
    dt = time.time() - t
    nodes = getattr(g, 'nodes_searched', 0)
    st = getattr(g, 'last_search_stats', {}) or {}
    print('SEARCH %s move=%s nodes=%d sec=%.3f mnps=%.2f stats=%s' %
          (name, mv, nodes, dt, nodes / dt / 1e6 if dt else 0, st))
