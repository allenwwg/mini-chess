import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, 'engines', 's2'))
from mini_chess_cy_s2_r6 import ChineseChess as R6

for d in (1, 2, 3, 4, 5):
    g = R6()
    g.use_opening_book = False
    g.use_pro_book = False
    g.use_endgame_book = False
    g.search_depth = d
    g.thinking_time = 120.0
    g.use_full_time_budget = True
    t = time.time()
    mv = g.iterative_deepening_search_single()
    dt = time.time() - t
    print('R6 native depth=%d nodes=%d sec=%.3f move=%s stats=%s' %
          (d, g.nodes_searched, dt, mv, g.last_search_stats))
