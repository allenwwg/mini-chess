"""Export native r6 long-check (Tiantian Xiangqi rule) behaviour.

Constructs the standard perpetual-check position used by test_regression.py:
  white king K(0,0), red rook R(0,3), black king k(9,4)
  cycle = (0,3->0,4), (9,4->9,3), (0,4->0,3), (9,3->9,4)
The red rook gives check on every red move; black king evades without checking.

Run with the Python 3.12 interpreter that has mini_chess_cy_s2_r6 installed.
Outputs: diag_longcheck_ref.json, diag_longcheck_ref.out (ASCII).
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, 'exp_bb', 's2'))
from mini_chess_cy_s2_r6 import ChineseChess as R6

CYCLE = [(0, 3, 0, 4), (9, 4, 9, 3), (0, 4, 0, 3), (9, 3, 9, 4)]
REF_JSON = os.path.join(HERE, 'diag_longcheck_ref.json')
REF_OUT = os.path.join(HERE, 'diag_longcheck_ref.out')

STATE_CODE = {None: 0, 'ongoing': 1, 'mutual': 2, 'red': 3, 'black': 4}
WINNER_CODE = {None: 0, 'red': 1, 'black': 2, 'draw': 3}


def make_position(cycles, mutual=False):
    g = R6()
    g.board = [['.' for _ in range(9)] for _ in range(10)]
    g.board[0][0] = 'K'
    g.board[0][3] = 'R'
    g.board[9][4] = 'k'
    g.use_opening_book = False
    g.use_pro_book = False
    g.use_endgame_book = False
    g.use_cache = False
    g.thinking_time = 60.0
    g.recalc_zobrist()
    for _ in range(cycles):
        for mv in CYCLE:
            g.make_move(*mv)
    if mutual:
        g.check_history = [('red', True), ('black', True)] * 6
    return g


def snapshot(name, cycles, mutual):
    g = make_position(cycles, mutual)
    st = g._longcheck_state()
    w = g.winner
    full = [tuple(m) for m in g.get_all_legal_moves()]
    filt = [tuple(m) for m in g._lc_filter(g.get_all_legal_moves())]
    removed = sorted(set(full) - set(filt))
    return {
        'name': name,
        'cycles': cycles,
        'mutual': mutual,
        'state': st,
        'state_code': STATE_CODE.get(st, -1),
        'winner': w,
        'winner_code': WINNER_CODE.get(w, -1),
        'game_over': bool(g.game_over),
        'full_count': len(full),
        'filtered_count': len(filt),
        'removed': [list(m) for m in removed],
        'check_history_len': len(g.check_history),
        'current_player': g.current_player,
    }


def main():
    cases = [
        snapshot('ongoing_2cycles', 2, False),
        snapshot('red_over_10cycles', 10, False),
        snapshot('mutual_3cycles_override', 3, True),
    ]
    board = [''.join(r) for r in make_position(0).board]
    ref = {'engine': 'native_r6', 'rule': 'tiantian', 'cycle': [list(m) for m in CYCLE],
           'board': board, 'cases': cases}
    with open(REF_JSON, 'w') as f:
        json.dump(ref, f)
    lines = ['native r6 long-check export (tiantian rule)',
             'board_rows=' + str(len(board)) + ' cycles=' + str(len(cases))]
    for c in cases:
        lines.append('case=%s state=%s(%d) winner=%s(%d) game_over=%s full=%d filt=%d removed=%s'
                     % (c['name'], c['state'], c['state_code'], c['winner'], c['winner_code'],
                        c['game_over'], c['full_count'], c['filtered_count'], c['removed']))
    lines.append('OK wrote diag_longcheck_ref.json')
    txt = '\n'.join(lines) + '\n'
    with open(REF_OUT, 'w') as f:
        f.write(txt)
    sys.stdout.write(txt)


if __name__ == '__main__':
    main()
