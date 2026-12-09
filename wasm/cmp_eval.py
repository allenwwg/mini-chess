import os
import sys
import json

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, 'engines', 's2'))
from mini_chess_cy_s2_r6 import ChineseChess as R6

g = R6()
g.use_opening_book = False
g.use_pro_book = False
g.use_endgame_book = False

out = {'init': g.evaluate_board(), 'seq': []}
seq = [(0, 0, 1, 0), (9, 5, 8, 4), (1, 0, 0, 0), (7, 7, 7, 4),
       (0, 8, 1, 8), (7, 1, 5, 1), (1, 8, 1, 3), (5, 1, 6, 1)]
for m in seq:
    cap = g.make_move(m[0], m[1], m[2], m[3], track_check=False)
    out['seq'].append([list(m), g.evaluate_board()])
with open(os.path.join(os.path.dirname(__file__), 'cmp_eval.json'), 'w') as f:
    json.dump(out, f)
print('init', out['init'])
print('seq', [x[1] for x in out['seq']])
