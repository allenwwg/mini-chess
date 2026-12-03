"""Stage 0B: read-only cProfile hotspot map (PY truth source + CY boundary).

Uses the shared QA helper module _bb_common (owned by qa). Creates ONLY
tools/_bb_profile.out and data/_bb_profile.json. cProfile cannot see inside a
compiled .pyd: CY rows are boundary call counts only, not internal timing.
"""
import sys
import os
import time
import cProfile
import pstats

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _bb_common as C

C.install_ascii(os.path.join(C.ROOT, 'tools', '_bb_profile.out'))

DEPTH = 4
POS_IDS = ('P00', 'P02', 'P03')  # gate POS0/POS1/POS2 under _bb_common.gen_positions()
KNOWN_SEQS = [
    [(2, 7, 2, 3), (9, 1, 7, 0), (2, 1, 2, 2), (9, 7, 7, 6),
     (2, 3, 4, 3), (9, 8, 7, 8), (0, 1, 2, 0), (6, 6, 5, 6)],
    [(2, 7, 2, 3), (9, 7, 7, 6), (2, 3, 6, 3), (7, 1, 7, 0),
     (0, 7, 2, 6), (7, 0, 7, 1), (6, 3, 7, 3), (7, 7, 1, 7),
     (2, 6, 0, 7), (1, 7, 1, 4)],
]
BUCKETS = {
    'movegen': ['get_all_legal_moves', 'get_capture_moves', 'get_piece_moves',
                'get_king_moves', 'get_advisor_moves', 'get_bishop_moves',
                'get_rook_moves', 'get_knight_moves', 'get_cannon_moves',
                'get_pawn_moves', 'is_valid_move'],
    'attack_check': ['is_under_attack', 'is_defended', 'is_in_check',
                     'kings_face_each_other_after_move'],
    'make_undo': ['make_move', 'undo_move', 'recalc_zobrist'],
    'eval': ['evaluate_board', 'evaluate_threats', 'evaluate_king_safety',
             'evaluate_center_control', 'evaluate_rook_positioning',
             'evaluate_connected_rooks', 'evaluate_passed_pawns',
             'evaluate_piece_coordination', 'evaluate_pawn_structure',
             '_build_attack_maps', 'get_position_value', 'get_piece_values',
             'get_position_tables', 'count_material'],
    'ordering': ['order_moves', 'update_killer_moves', 'update_history'],
    'tt_zobrist': ['probe_tt', 'store_tt_entry', 'get_zobrist_key'],
    'search': ['alpha_beta_search', 'quiescence_search'],
}
NAME2BUCKET = dict((n, b) for b, ns in BUCKETS.items() for n in ns)


def hashes():
    return dict((n, C.sha8(os.path.join(C.ROOT, n))) for n in C.PROD_HASHES)


def reset_cache(g):
    g.transposition_table = {}
    g.killer_moves = [[None, None] for _ in range(g.max_ply)]
    g.history_table = {}
    g.search_generation = 0
    g.nodes_searched = 0
    g.thinking_time = 300
    g._effective_time_limit = 300
    g.stop_requested = False


def collect(mod, pid, spec, depth):
    g = C.fresh(mod)
    C.prepare(g, spec)
    reset_cache(g)
    pr = cProfile.Profile()
    t0 = time.time()
    pr.enable()
    v = g.alpha_beta_search(depth, -10 ** 9, 10 ** 9,
                            g.current_player == 'red', time.time())
    pr.disable()
    wall = time.time() - t0
    rows = []
    for key, (cc, nc, tt, ct, _callers) in pstats.Stats(pr).stats.items():
        rows.append({'name': key[2], 'callers': cc, 'calls': nc,
                     'tottime': round(tt, 6), 'cumtime': round(ct, 6)})
    agg = {}
    for r in rows:
        b = NAME2BUCKET.get(r['name'], 'other')
        a = agg.setdefault(b, {'tottime': 0.0, 'cumtime': 0.0, 'calls': 0})
        a['tottime'] += r['tottime']
        a['cumtime'] += r['cumtime']
        a['calls'] += r['calls']
    tot = sum(a['tottime'] for a in agg.values())
    for a in agg.values():
        a['tottime'] = round(a['tottime'], 6)
        a['cumtime'] = round(a['cumtime'], 6)
        a['share_pct'] = round(100.0 * a['tottime'] / tot, 2) if tot else 0.0
    print('%s %s depth=%d value=%s nodes=%d wall=%.3fs profiled=%d'
          % (_TAG, pid, depth, v, g.nodes_searched, wall, len(rows)))
    print('  buckets=%s'
          % ', '.join('%s %.2f%% n=%d' % (b, agg[b]['share_pct'], agg[b]['calls'])
                      for b in sorted(agg, key=lambda x: -agg[x]['tottime'])))
    return {'pid': pid, 'spec': spec if isinstance(spec, list) else [], 'depth': depth,
            'value': v, 'nodes': g.nodes_searched, 'wall': round(wall, 6),
            'buckets': agg, 'top_tottime': sorted(rows, key=lambda x: -x['tottime'])[:40],
            'top_cumtime': sorted(rows, key=lambda x: -x['cumtime'])[:30]}


print('=== STAGE 0B CPROFILE HOTSPOT MAP ===')
print('python=%s impl=%s head=%s depth=%d'
      % (sys.version.split()[0], sys.implementation.name, C.git_head(), DEPTH))
h_before = hashes()
print('HASHES_BEFORE %s' % h_before)

all_pos = C.gen_positions()
positions = [p for p in all_pos if p[0] in POS_IDS]
oracle_ok = (len(positions) == len(POS_IDS)
             and positions[1][1] == KNOWN_SEQS[0]
             and positions[2][1] == KNOWN_SEQS[1])
print('GATE_POSITION_ORACLE match_known=%s ids=%s'
      % (oracle_ok, [p[0] for p in positions]))

_TAG = 'PY'
PY = C.load_module('mini_chess')
py_runs = [collect(PY, pid, spec, DEPTH) for pid, spec in positions]

_TAG = 'CY'
cy_runs = []
try:
    CY = C.load_module('mini_chess_cy')
    cy_runs = [collect(CY, pid, spec, DEPTH) for pid, spec in positions]
except Exception as exc:
    print('CY_BOUNDARY_SKIP %r' % (exc,))

h_after = hashes()
unchanged = (h_before == h_after)
print('HASHES_AFTER %s' % h_after)
print('PRODUCTION_UNCHANGED=%s' % unchanged)
print('NOTE: cProfile cannot see inside .pyd; CY rows are boundary calls only')
print('DONE')

C.write_json(os.path.join(C.ROOT, 'data', '_bb_profile.json'), {
    'python': sys.version.split()[0], 'depth': DEPTH,
    'gate_position_oracle_match': oracle_ok,
    'py_runs': py_runs, 'cy_boundary_runs': cy_runs,
    'hashes_before': h_before, 'hashes_after': h_after,
    'production_unchanged': unchanged,
})
sys.exit(0 if unchanged and oracle_ok else 1)
