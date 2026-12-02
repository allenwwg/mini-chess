"""m2atk smoke: bitmask attack map vs m2bc set map, eval/search equivalence.

ASCII output, line by line. Read-only w.r.t. production files.
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'tools'))
sys.path.insert(0, os.path.join(ROOT, 'exp_bb', 's2'))

import _bb_common as C
import mini_chess_cy_s2_m2bc as B
import mini_chess_cy_s2_m2atk as A


def reset_search(g):
    g.transposition_table = {}
    g.killer_moves = [[None, None] for _ in range(g.max_ply)]
    g.history_table = {}
    g.search_generation = 0
    g.nodes_searched = 0
    g.thinking_time = 300
    g._effective_time_limit = 300
    g.stop_requested = False


def masks_to_sets(masks):
    rlo, rhi, blo, bhi = masks
    red = set()
    black = set()
    for s in range(90):
        if s < 64:
            if (rlo >> s) & 1:
                red.add((s // 9, s % 9))
            if (blo >> s) & 1:
                black.add((s // 9, s % 9))
        else:
            if (rhi >> (s - 64)) & 1:
                red.add((s // 9, s % 9))
            if (bhi >> (s - 64)) & 1:
                black.add((s // 9, s % 9))
    return red, black


def main():
    specs = dict(C.gen_positions())
    pids = ('P00', 'P01', 'P05', 'P10', 'E01', 'E02', 'E03')
    all_ok = True
    for pid in pids:
        gb = B.ChineseChess()
        ga = A.ChineseChess()
        C.prepare(gb, specs[pid])
        C.prepare(ga, specs[pid])
        bmaps = gb._build_attack_maps()
        amasks = ga._build_attack_masks()
        asets = masks_to_sets(amasks)
        maps_eq = (bmaps[0] == asets[0] and bmaps[1] == asets[1])
        threat_eq = (gb.evaluate_threats(bmaps) == ga.evaluate_threats(amasks))
        center_eq = (gb.evaluate_center_control(bmaps)
                     == ga.evaluate_center_control(amasks))
        eval_b = gb.evaluate_board()
        eval_a = ga.evaluate_board()
        eval_eq = eval_b == eval_a
        ok = maps_eq and threat_eq and center_eq and eval_eq
        all_ok = all_ok and ok
        print('%s maps=%s threat=%s center=%s eval=%s (%s/%s)'
              % (pid, maps_eq, threat_eq, center_eq, eval_eq, eval_a, eval_b))
        if not maps_eq:
            print('  red_only_b=%s red_only_a=%s' % (
                sorted(bmaps[0] - asets[0])[:8], sorted(asets[0] - bmaps[0])[:8]))
            print('  blk_only_b=%s blk_only_a=%s' % (
                sorted(bmaps[1] - asets[1])[:8], sorted(asets[1] - bmaps[1])[:8]))
    print('MAP_EVAL_ALL_EQ=%s' % all_ok)

    print('--- search d4 ---')
    search_ok = True
    for pid in ('P00', 'P02', 'P03'):
        gb = B.ChineseChess()
        ga = A.ChineseChess()
        C.prepare(gb, specs[pid])
        C.prepare(ga, specs[pid])
        import time
        for g in (gb, ga):
            g.use_opening_book = False
            g.use_pro_book = False
            g.use_endgame_book = False
            reset_search(g)
        t0 = time.time()
        vb = gb.alpha_beta_search(4, -10**9, 10**9, gb.current_player == 'red', t0)
        va = ga.alpha_beta_search(4, -10**9, 10**9, ga.current_player == 'red', t0)
        eq = (vb == va and gb.nodes_searched == ga.nodes_searched)
        search_ok = search_ok and eq
        print('%s value=%s/%s nodes=%d/%d eq=%s'
              % (pid, va, vb, ga.nodes_searched, gb.nodes_searched, eq))
    print('SEARCH_ALL_EQ=%s' % search_ok)


if __name__ == '__main__':
    main()
