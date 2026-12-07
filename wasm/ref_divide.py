import os
import sys
import json

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from mini_chess import ChineseChess

g = ChineseChess()
g.use_opening_book = False
g.use_pro_book = False
g.use_endgame_book = False

d1 = [list(m) for m in g.get_all_legal_moves()]
d2 = []
for m in d1:
    cap = g.make_move(m[0], m[1], m[2], m[3], track_check=False)
    d2.append([m, len(g.get_all_legal_moves())])
    g.undo_move(m[0], m[1], m[2], m[3], cap)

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


totals = {str(d): perft(g, d) for d in (1, 2, 3, 4)}
with open(os.path.join(os.path.dirname(__file__), 'ref_divide.json'), 'w') as f:
    json.dump({'d1': d1, 'd2': d2, 'totals': totals}, f)
