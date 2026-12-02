"""m2atk micro: eval/attack-map timing vs m2bc on fixed positions."""
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'tools'))
sys.path.insert(0, os.path.join(ROOT, 'exp_bb', 's2'))

import _bb_common as C
import mini_chess_cy_s2_m2bc as B
import mini_chess_cy_s2_m2atk as A

N = 3000


def us(fn):
    t0 = time.perf_counter()
    for _ in range(N):
        fn()
    return (time.perf_counter() - t0) / N * 1e6


def main():
    specs = dict(C.gen_positions())
    print('%-5s %8s %8s %8s %8s' % ('pos', 'bc_eval', 'atk_eval', 'bc_map', 'atk_map'))
    for pid in ('P00', 'P01', 'P05', 'P10', 'E01', 'E02', 'E03'):
        gb = B.ChineseChess()
        ga = A.ChineseChess()
        C.prepare(gb, specs[pid])
        C.prepare(ga, specs[pid])
        be = us(gb.evaluate_board)
        ae = us(ga.evaluate_board)
        bm = us(gb._build_attack_maps)
        am = us(ga._build_attack_masks)
        print('%-5s %8.2f %8.2f %8.2f %8.2f  speedup=%.3f'
              % (pid, be, ae, bm, am, be / ae))


if __name__ == '__main__':
    main()
