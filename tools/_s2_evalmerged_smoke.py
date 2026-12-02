"""FASTGEN smoke: legal move list equality vs evalinc on many positions."""
import os
import sys
import random

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'tools'))
sys.path.insert(0, os.path.join(ROOT, 'exp_bb', 's2'))

import _bb_common as C
import mini_chess_cy_s2_evalinc as B
import mini_chess_cy_s2_evalmerged as A


def compare(gb, ga, tag, counts):
    counts['positions'] += 1
    in_check = gb.is_in_check(gb.current_player)
    if in_check:
        counts['in_check'] += 1
    lb = gb._legal_moves_packed()
    la = ga._legal_moves_packed()
    tb = gb.get_all_legal_moves()
    ta = ga.get_all_legal_moves()
    if lb != la or tb != ta:
        counts['mismatch'] += 1
        if counts['mismatch'] <= 3:
            print('MISMATCH %s in_check=%s packed=%s/%s tuples=%s/%s'
                  % (tag, in_check, lb[:8], la[:8], tb[:3], ta[:3]))


def main():
    counts = {'positions': 0, 'in_check': 0, 'mismatch': 0}
    specs = dict(C.gen_positions())
    for pid, spec in specs.items():
        gb, ga = B.ChineseChess(), A.ChineseChess()
        C.prepare(gb, spec)
        C.prepare(ga, spec)
        compare(gb, ga, pid, counts)
    for seed in range(6):
        rnd = random.Random(20261202 + seed)
        gb, ga = B.ChineseChess(), A.ChineseChess()
        for ply in range(60):
            legal = gb.get_all_legal_moves()
            if not legal:
                break
            compare(gb, ga, 'seed%d-ply%d' % (seed, ply), counts)
            mv = legal[rnd.randrange(len(legal))]
            gb.make_move(*mv)
            ga.make_move(*mv)
    print('EVALMERGED_EQ positions=%d in_check=%d mismatch=%d'
          % (counts['positions'], counts['in_check'], counts['mismatch']))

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

    print('--- legal micro (5000 calls) ---')
    import time
    for pid in ('P00', 'P02', 'P03'):
        gb, ga = B.ChineseChess(), A.ChineseChess()
        C.prepare(gb, specs[pid])
        C.prepare(ga, specs[pid])
        n = 5000
        t0 = time.perf_counter()
        for _ in range(n):
            gb._legal_moves_packed()
        base = (time.perf_counter() - t0) / n * 1e6
        t0 = time.perf_counter()
        for _ in range(n):
            ga._legal_moves_packed()
        cand = (time.perf_counter() - t0) / n * 1e6
        print('%s base=%.2fus cand=%.2fus speedup=%.2fx'
              % (pid, base, cand, base / cand))


if __name__ == '__main__':
    main()
