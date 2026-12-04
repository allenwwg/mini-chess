"""Standard M2+ step: tree-neutrality direct A/B of candidate vs its stated base.
For any candidate whose base != M0, gate strict SEARCH nodes diff (vs M0 oracle)
is recorded only; tree neutrality is decided by this vs-base A/B (value+nodes
must match exactly at every position/depth). Authorized: tools/_s2_*.
ASCII, line-buffered, self-writing .out per (candidate, base) pair so a
cross-base check cannot overwrite the primary-base evidence.

Usage: python -u tools/_s2_tree_neutral.py --base <module> --cand <module>
Defaults: --base mini_chess_cy_s2_m1 --cand mini_chess_cy_s2_m2a
Evidence artifact for the original M2a run stays tools/_s2_m2a_tree_neutral.out.
"""
import os
import sys
import io
import time
import contextlib
import importlib.util

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for p in (ROOT, os.path.join(ROOT, 'tools')):
    if p not in sys.path:
        sys.path.insert(0, p)
import _bb_common as C

BASE = 'mini_chess_cy_s2_m1'
CAND = 'mini_chess_cy_s2_m2a'
argv = sys.argv[1:]
for i, a in enumerate(argv):
    if a == '--base' and i + 1 < len(argv):
        BASE = argv[i + 1]
    elif a == '--cand' and i + 1 < len(argv):
        CAND = argv[i + 1]

OUT = os.path.join(ROOT, 'tools', '_s2_tree_neutral_%s_vs_%s.out' % (CAND, BASE))
C.install_ascii(OUT)

INF = 10 ** 9
CONFIG = {'P00': 4, 'P02': 4, 'P03': 4, 'E01': 5, 'E02': 5, 'E03': 5}


def load(name):
    path = os.path.join(ROOT, 'exp_bb', 's2', name + '.cp312-win_amd64.pyd')
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    with contextlib.redirect_stdout(io.StringIO()):
        spec.loader.exec_module(mod)
    return mod


def reset(g):
    g.transposition_table = {}
    g.killer_moves = [[None, None] for _ in range(g.max_ply)]
    g.history_table = {}
    if hasattr(g, '_reset_search_state_c'):  # R5: C 侧 killer/history 同步清零
        g._reset_search_state_c()
    g.search_generation = 0
    g.nodes_searched = 0
    g.thinking_time = 300
    g._effective_time_limit = 300
    g.stop_requested = False


def probe(mod, spec, depth):
    g = C.fresh(mod)
    C.prepare(g, spec)
    reset(g)
    t0 = time.time()
    v = g.alpha_beta_search(depth, -INF, INF, g.current_player == 'red', t0)
    return v, g.nodes_searched


def main():
    print('=== TREE NEUTRALITY: %s vs BASE %s ===' % (CAND, BASE))
    print('gate oracle = M0 baseline (pre-D10); this check isolates candidate vs its base')
    base_mod = load(BASE)
    cand_mod = load(CAND)
    pos = dict(C.gen_positions())
    all_eq = True
    for pid, d in sorted(CONFIG.items()):
        spec = pos[pid]
        vb, nb = probe(base_mod, spec, d)
        vc, nc = probe(cand_mod, spec, d)
        eq = (vb == vc and nb == nc)
        all_eq = all_eq and eq
        print('%s d%d base(v=%s,n=%s) cand(v=%s,n=%s) %s' %
              (pid, d, vb, nb, vc, nc, 'EQ' if eq else 'DIFF'))
    print('[RESULT] %s' % ('TREE_NEUTRAL_VS_BASE' if all_eq else 'NOT_TREE_NEUTRAL'))


if __name__ == '__main__':
    main()
