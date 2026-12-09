"""Export native r6 long-check (Tiantian Xiangqi rule) behaviour.

Standard perpetual-check position: white king K(0,0), red rook R, black king k.
Cycle = (0,3->0,4), (9,4->9,3), (0,4->0,3), (9,3->9,4): the red rook gives
check on every red move; black king evades without checking.

Cases include a "polluted prefix" family: quiet opening moves played before
the cycle begins (rook starts at (0,5), shuffles without checking). This
reproduces a real game -- pre-cycle quiet moves must NOT veto perpetual-check
detection inside the repetition window (regression for the wasm
longcheck_state bug that scanned the whole move history from move 1).

Run with the Python 3.12 interpreter that can import mini_chess_cy_s2_r6
(e.g. e:/works/stocker/.venv/Scripts/python.exe; the cp312 pyd lives in
engines/s2 which this script puts on sys.path).
Outputs: diag_longcheck_ref.json, diag_longcheck_ref.out (ASCII).
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, 'engines', 's2'))
from mini_chess_cy_s2_r6 import ChineseChess as R6

CYCLE = [(0, 3, 0, 4), (9, 4, 9, 3), (0, 4, 0, 3), (9, 3, 9, 4)]
PREFIX = [(0, 5, 0, 1), (9, 4, 9, 5), (0, 1, 0, 3), (9, 5, 9, 4)]

REF_JSON = os.path.join(HERE, 'diag_longcheck_ref.json')
REF_OUT = os.path.join(HERE, 'diag_longcheck_ref.out')

STATE_CODE = {None: 0, 'ongoing': 1, 'mutual': 2, 'red': 3, 'black': 4}
WINNER_CODE = {None: 0, 'red': 1, 'black': 2, 'draw': 3}


def make_board(cells):
    rows = [['.' for _ in range(9)] for _ in range(10)]
    for (r, c), p in cells.items():
        rows[r][c] = p
    return rows


BOARD_STD = make_board({(0, 0): 'K', (0, 3): 'R', (9, 4): 'k'})
BOARD_PRE = make_board({(0, 0): 'K', (0, 5): 'R', (9, 4): 'k'})


def make_position(board, plays, check_history=None):
    g = R6()
    g.board = [row[:] for row in board]
    g.use_opening_book = False
    g.use_pro_book = False
    g.use_endgame_book = False
    g.use_cache = False
    g.thinking_time = 60.0
    g.recalc_zobrist()
    for mv in plays:
        g.make_move(*mv)
    if check_history is not None:
        g.check_history = check_history
    return g


def snapshot(name, board, plays, check_history=None):
    g = make_position(board, plays, check_history)
    st = g._longcheck_state()
    w = g.winner
    full = [tuple(m) for m in g.get_all_legal_moves()]
    filt = [tuple(m) for m in g._lc_filter(g.get_all_legal_moves())]
    removed = sorted(set(full) - set(filt))
    return {
        'name': name,
        'board': [''.join(r) for r in board],
        'plays': [list(m) for m in plays],
        'lc_sides': ([1 if s == 'red' else 2 for s, _ in check_history]
                     if check_history is not None else None),
        'lc_gave': ([1 if v else 0 for _, v in check_history]
                    if check_history is not None else None),
        'state': st,
        'state_code': STATE_CODE.get(st, -1),
        'winner': w,
        'winner_code': WINNER_CODE.get(w, -1),
        'game_over': bool(g.game_over),
        'full_count': len(full),
        'filtered_count': len(filt),
        'removed': [list(m) for m in removed],
    }


def main():
    quiet4 = [('red', False), ('black', False), ('red', False), ('black', False)]
    cases = [
        snapshot('ongoing_2cycles', BOARD_STD, CYCLE * 2),
        snapshot('red_over_10cycles', BOARD_STD, CYCLE * 10),
        snapshot('mutual_3cycles_override', BOARD_STD, CYCLE * 3,
                 [('red', True), ('black', True)] * 6),
        # polluted-prefix regressions: quiet opening moves before the cycle
        snapshot('prefix_ongoing_2cyc', BOARD_PRE, PREFIX + CYCLE * 2),
        snapshot('prefix_over_4cyc', BOARD_PRE, PREFIX + CYCLE * 4),
        snapshot('prefix_mutual_3cyc', BOARD_PRE, PREFIX + CYCLE * 3,
                 quiet4 + [('red', True), ('black', True)] * 6),
    ]
    ref = {'engine': 'native_r6', 'rule': 'tiantian', 'cases': cases}
    with open(REF_JSON, 'w') as f:
        json.dump(ref, f)
    lines = ['native r6 long-check export (tiantian rule)',
             'cases=' + str(len(cases))]
    for c in cases:
        lines.append('case=%s state=%s(%d) winner=%s(%d) game_over=%s '
                     'full=%d filt=%d removed=%s'
                     % (c['name'], c['state'], c['state_code'], c['winner'],
                        c['winner_code'], c['game_over'], c['full_count'],
                        c['filtered_count'], c['removed']))
    lines.append('OK wrote diag_longcheck_ref.json')
    txt = '\n'.join(lines) + '\n'
    with open(REF_OUT, 'w') as f:
        f.write(txt)
    sys.stdout.write(txt)


if __name__ == '__main__':
    main()