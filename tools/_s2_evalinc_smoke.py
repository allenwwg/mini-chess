"""EVALINC smoke: four incremental eval terms vs caponly on many positions."""
import os
import sys
import random

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'tools'))
sys.path.insert(0, os.path.join(ROOT, 'exp_bb', 's2'))

import _bb_common as C
import mini_chess_cy_s2_caponly as B
import mini_chess_cy_s2_evalinc as A

TERMS = (
    'evaluate_rook_positioning',
    'evaluate_connected_rooks',
    'evaluate_piece_coordination',
    'evaluate_pawn_structure',
)


def compare(gb, ga, tag, counts):
    counts['positions'] += 1
    bad = False
    for name in TERMS:
        vb = getattr(gb, name)()
        va = getattr(ga, name)()
        if vb != va:
            bad = True
            if counts['mismatch'] < 5:
                print('MISMATCH %s %s base=%s cand=%s' % (tag, name, vb, va))
    eb = gb.evaluate_board()
    ea = ga.evaluate_board()
    if eb != ea:
        bad = True
        if counts['mismatch'] < 5:
            print('MISMATCH %s eval base=%s cand=%s' % (tag, eb, ea))
    if bad:
        counts['mismatch'] += 1


def main():
    counts = {'positions': 0, 'mismatch': 0}
    specs = dict(C.gen_positions())
    for pid, spec in specs.items():
        gb, ga = B.ChineseChess(), A.ChineseChess()
        C.prepare(gb, spec)
        C.prepare(ga, spec)
        compare(gb, ga, pid, counts)
    for seed in range(6):
        rnd = random.Random(20261202 + seed)
        gb, ga = B.ChineseChess(), A.ChineseChess()
        played = []
        for ply in range(60):
            legal = gb.get_all_legal_moves()
            if not legal:
                break
            compare(gb, ga, 'seed%d-ply%d' % (seed, ply), counts)
            mv = legal[rnd.randrange(len(legal))]
            capb = gb.make_move(*mv)
            capa = ga.make_move(*mv)
            assert capb == capa
            played.append((mv, capb))
        compare(gb, ga, 'seed%d-end' % seed, counts)
        for mv, cap in reversed(played):
            gb.undo_move(*mv, cap)
            ga.undo_move(*mv, cap)
        compare(gb, ga, 'seed%d-undone' % seed, counts)
    print('EVALINC_EQ positions=%d mismatch=%d'
          % (counts['positions'], counts['mismatch']))

    print('--- search d4 ---')
    ok = True
    for pid in ('P00', 'P02', 'P03'):
        gb, ga = B.ChineseChess(), A.ChineseChess()
        C.prepare(gb, specs[pid])
        C.prepare(ga, specs[pid])
        for g in (gb, ga):
            g.use_opening_book = g.use_pro_book = g.use_endgame_book = False
            g.transposition_table = {}
            g.killer_moves = [[None, None] for _ in range(g.max_ply)]
            g.history_table = {}
            g.search_generation = 0
            g.nodes_searched = 0
            g.thinking_time = 300
            g._effective_time_limit = 300
            g.stop_requested = False
        import time
        t0 = time.time()
        vb = gb.alpha_beta_search(4, -10**9, 10**9, gb.current_player == 'red', t0)
        va = ga.alpha_beta_search(4, -10**9, 10**9, ga.current_player == 'red', t0)
        eq = (vb == va and gb.nodes_searched == ga.nodes_searched)
        ok = ok and eq
        print('%s value=%s/%s nodes=%d/%d eq=%s'
              % (pid, va, vb, ga.nodes_searched, gb.nodes_searched, eq))
    print('SEARCH_ALL_EQ=%s' % ok)


if __name__ == '__main__':
    main()
