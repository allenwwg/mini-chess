"""Micro-profile of m2bc eval subcomponents on P00 (read-only diagnostic).

ASCII output, line by line. Uses the same fixed position as S0/S2 benches.
"""
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'tools'))
sys.path.insert(0, os.path.join(ROOT, 'exp_bb', 's2'))

import _bb_common as C
import mini_chess_cy_s2_m2bc as M


def bench(name, fn, n=3000):
    t0 = time.perf_counter()
    for _ in range(n):
        fn()
    us = (time.perf_counter() - t0) / n * 1e6
    print('%-12s %8.2f us' % (name, us))


CODE = {'K': 1, 'A': 2, 'B': 3, 'R': 4, 'H': 5, 'C': 6, 'P': 7}
PV = [0, 10000, 200, 200, 500, 300, 300, 100]


def reverse_eval(g):
    """Threats + center control with only reverse attacks_to queries."""
    threat = 0
    for r in range(10):
        for c in range(9):
            ch = g.board[r][c]
            if ch == '.':
                continue
            a = CODE[ch.upper()]
            if a == 1:
                continue
            red = ch.isupper()
            if g.attacks_to(r, c, 'red' if red else 'black'):
                defended = g.attacks_to(r, c, 'black' if red else 'red')
                penalty = PV[a] * (0.05 if defended else 0.1)
                threat += -penalty if red else penalty
    center = 0
    for row in (4, 5):
        for col in (3, 4, 5):
            if g.attacks_to(row, col, 'black'):
                center += 3
            if g.attacks_to(row, col, 'red'):
                center -= 3
            v = g.board[row][col]
            if v != '.':
                center += 2 if v.isupper() else -2
    return threat, center


def check_reverse(specs):
    print('--- reverse equivalence ---')
    for pid in ('P00', 'P01', 'P05', 'P10', 'E01', 'E02', 'E03'):
        g = M.ChineseChess()
        C.prepare(g, specs[pid])
        am = g._build_attack_maps()
        want = (g.evaluate_threats(am), g.evaluate_center_control(am))
        got = reverse_eval(g)
        t0 = time.perf_counter()
        for _ in range(2000):
            reverse_eval(g)
        us = (time.perf_counter() - t0) / 2000 * 1e6
        t0 = time.perf_counter()
        for _ in range(2000):
            a2 = g._build_attack_maps()
            pair = (g.evaluate_threats(a2), g.evaluate_center_control(a2))
        us2 = (time.perf_counter() - t0) / 2000 * 1e6
        print('%s eq=%s want=%s got=%s reverse=%5.2fus map=%5.2fus'
              % (pid, want == got, want, got, us, us2))


def main():
    g = M.ChineseChess()
    C.prepare(g, [])
    am = g._build_attack_maps()
    items = [
        ('evaluate', lambda: g.evaluate_board()),
        ('atk_map', lambda: g._build_attack_maps()),
        ('king', lambda: g.evaluate_king_safety('red')),
        ('center', lambda: g.evaluate_center_control(am)),
        ('threats', lambda: g.evaluate_threats(am)),
        ('rookpos', lambda: g.evaluate_rook_positioning()),
        ('connrook', lambda: g.evaluate_connected_rooks()),
        ('pawnadv', lambda: g.evaluate_passed_pawns()),
        ('coord', lambda: g.evaluate_piece_coordination()),
        ('pawnstruct', lambda: g.evaluate_pawn_structure()),
        ('legal_moves', lambda: g.get_all_legal_moves()),
        ('attacks_to', lambda: g.attacks_to(4, 4, 'red')),
        ('piece_moves_all', lambda: [g.get_piece_moves(r, c)
                                     for r in range(10) for c in range(9)
                                     if g.board[r][c] != '.']),
    ]
    for name, fn in items:
        bench(name, fn)

    print('--- positions ---')
    specs = dict(C.gen_positions())
    check_reverse(specs)
    for pid in ('P00', 'P01', 'P05', 'P10'):
        g2 = M.ChineseChess()
        C.prepare(g2, specs[pid])
        n_piece = sum(1 for r in range(10) for c in range(9)
                      if g2.board[r][c] != '.')
        t0 = time.perf_counter()
        for _ in range(2000):
            g2._build_attack_maps()
        amp = (time.perf_counter() - t0) / 2000 * 1e6
        t0 = time.perf_counter()
        for _ in range(2000):
            for r in range(10):
                for c in range(9):
                    if g2.board[r][c] != '.':
                        g2.attacks_to(r, c, 'red')
                        g2.attacks_to(r, c, 'black')
        atq = (time.perf_counter() - t0) / 2000 * 1e6
        t0 = time.perf_counter()
        for _ in range(2000):
            g2.evaluate_board()
        ev = (time.perf_counter() - t0) / 2000 * 1e6
        t0 = time.perf_counter()
        for _ in range(2000):
            g2.get_all_legal_moves()
        lm = (time.perf_counter() - t0) / 2000 * 1e6
        print('%s pieces=%d atk_map=%6.2fus all_reverse=%6.2fus eval=%6.2fus legal=%6.2fus'
              % (pid, n_piece, amp, atq, ev, lm))


if __name__ == '__main__':
    main()
