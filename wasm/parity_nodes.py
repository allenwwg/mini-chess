"""Export native r6 fixed-depth search node counts (initial position).

Run with the Python 3.12 interpreter that has mini_chess_cy_s2_r6 installed.
Outputs: parity_nodes_ref.json, parity_nodes_ref.out (ASCII).
"""
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, 'engines', 's2'))
from mini_chess_cy_s2_r6 import ChineseChess as R6

DEPTHS = [1, 2, 3, 4, 5]
TIME_S = 120.0
REF_JSON = os.path.join(HERE, 'parity_nodes_ref.json')
REF_OUT = os.path.join(HERE, 'parity_nodes_ref.out')


def fresh():
    g = R6()
    g.use_opening_book = False
    g.use_pro_book = False
    g.use_endgame_book = False
    return g


def main():
    rows = []
    for d in DEPTHS:
        g = fresh()
        g.search_depth = d
        g.thinking_time = TIME_S
        g.use_full_time_budget = True
        t0 = time.time()
        mv = g.iterative_deepening_search_single()
        rows.append({
            'depth': d,
            'nodes': int(g.nodes_searched),
            'move': str(mv),
            'stats': str(g.last_search_stats),
            'sec': round(time.time() - t0, 3),
        })
    ref = {'engine': 'native_r6', 'time_s': TIME_S, 'rows': rows}
    with open(REF_JSON, 'w') as f:
        json.dump(ref, f)
    lines = ['native r6 fixed-depth nodes (initial position)',
             'time_s=%d' % TIME_S]
    for r in rows:
        lines.append('depth=%d nodes=%d move=%s sec=%.3f'
                     % (r['depth'], r['nodes'], r['move'], r['sec']))
    lines.append('OK wrote parity_nodes_ref.json')
    txt = '\n'.join(lines) + '\n'
    with open(REF_OUT, 'w') as f:
        f.write(txt)
    sys.stdout.write(txt)


if __name__ == '__main__':
    main()
