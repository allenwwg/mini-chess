"""Export native r6 evaluate_board() over random legal move sequences.

Run with the Python 3.12 interpreter that has mini_chess_cy_s2_r6 installed:
  C:\\Users\\wangwenguang\\.cache\\codex-runtimes\\codex-primary-runtime\\dependencies\\python\\python.exe wasm/parity_eval.py

Outputs (ASCII):
  parity_eval_ref.json  - reference positions, consumed by parity_eval.mjs
  parity_eval_ref.out   - human readable log
"""
import json
import os
import random
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, 'engines', 's2'))
from mini_chess_cy_s2_r6 import ChineseChess as R6

SEED = 20261206
N_SEQ = 40
MAX_PLIES = 20
REF_JSON = os.path.join(HERE, 'parity_eval_ref.json')
REF_OUT = os.path.join(HERE, 'parity_eval_ref.out')


def fresh():
    g = R6()
    g.use_opening_book = False
    g.use_pro_book = False
    g.use_endgame_book = False
    return g


def main():
    rng = random.Random(SEED)
    init_eval = int(fresh().evaluate_board())
    ref = {
        'engine': 'native_r6',
        'seed': SEED,
        'n_seq': N_SEQ,
        'max_plies': MAX_PLIES,
        'init_eval': init_eval,
        'seqs': [],
    }
    total = 0
    for si in range(N_SEQ):
        g = fresh()
        moves = []
        evals = [int(g.evaluate_board())]
        for _ in range(MAX_PLIES):
            if g.winner is not None:
                break
            legal = [tuple(m) for m in g.get_all_legal_moves()]
            if not legal:
                break
            m = rng.choice(legal)
            g.make_move(m[0], m[1], m[2], m[3], track_check=False)
            moves.append([int(m[0]), int(m[1]), int(m[2]), int(m[3])])
            evals.append(int(g.evaluate_board()))
        total += len(evals)
        ref['seqs'].append({'moves': moves, 'evals': evals})
    with open(REF_JSON, 'w') as f:
        json.dump(ref, f)
    all_evals = [e for s in ref['seqs'] for e in s['evals']]
    lines = [
        'native r6 evaluate export',
        'seed=%d n_seq=%d max_plies=%d total_positions=%d'
        % (SEED, N_SEQ, MAX_PLIES, total),
        'init_eval=%d eval_range=[%d,%d]'
        % (init_eval, min(all_evals), max(all_evals)),
        'OK wrote parity_eval_ref.json',
    ]
    txt = '\n'.join(lines) + '\n'
    with open(REF_OUT, 'w') as f:
        f.write(txt)
    sys.stdout.write(txt)


if __name__ == '__main__':
    main()
