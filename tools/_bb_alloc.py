"""Stage 0B: read-only allocation-residual diagnostic (PY truth source).

Uses shared QA helper _bb_common. Creates ONLY tools/_bb_alloc.out and
data/_bb_alloc.json. Monkeypatching is IN-MEMORY on a fresh engine instance;
production files are never written. Counts feed the S1a/S1b/S1c object
allocation semantic gates.
"""
import sys
import os
import time
import tracemalloc

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _bb_common as C

C.install_ascii(os.path.join(C.ROOT, 'tools', '_bb_alloc.out'))

DEPTH = 3
POS_IDS = ('P00', 'P02', 'P03')
KNOWN_SEQS = [
    [(2, 7, 2, 3), (9, 1, 7, 0), (2, 1, 2, 2), (9, 7, 7, 6),
     (2, 3, 4, 3), (9, 8, 7, 8), (0, 1, 2, 0), (6, 6, 5, 6)],
    [(2, 7, 2, 3), (9, 7, 7, 6), (2, 3, 6, 3), (7, 1, 7, 0),
     (0, 7, 2, 6), (7, 0, 7, 1), (6, 3, 7, 3), (7, 7, 1, 7),
     (2, 6, 0, 7), (1, 7, 1, 4)],
]


def hashes():
    return dict((n, C.sha8(os.path.join(C.ROOT, n))) for n in C.PROD_HASHES)


def measure(g, pid, depth):
    g.transposition_table = {}
    g.killer_moves = [[None, None] for _ in range(g.max_ply)]
    g.history_table = {}
    g.search_generation = 0
    g.nodes_searched = 0
    g.thinking_time = 300
    g._effective_time_limit = 300
    g.stop_requested = False

    stats = {'piece_moves_calls': 0, 'piece_moves_tuples': 0,
             'order_calls': 0, 'order_in': 0, 'order_out': 0,
             'make_calls': 0, 'undo_calls': 0}
    orig_piece = g.get_piece_moves
    orig_order = g.order_moves
    orig_make = g.make_move
    orig_undo = g.undo_move

    def piece(r, c):
        out = orig_piece(r, c)
        stats['piece_moves_calls'] += 1
        stats['piece_moves_tuples'] += len(out)
        return out

    def order(moves, ply=0, tt_move=None):
        out = orig_order(moves, ply, tt_move)
        stats['order_calls'] += 1
        stats['order_in'] += len(moves)
        stats['order_out'] += len(out)
        return out

    def make(sr, sc, er, ec, track_check=True):
        stats['make_calls'] += 1
        return orig_make(sr, sc, er, ec, track_check)

    def undo(sr, sc, er, ec, cap):
        stats['undo_calls'] += 1
        return orig_undo(sr, sc, er, ec, cap)

    g.get_piece_moves = piece
    g.order_moves = order
    g.make_move = make
    g.undo_move = undo

    tracemalloc.start()
    t0 = time.time()
    v = g.alpha_beta_search(depth, -10 ** 9, 10 ** 9,
                            g.current_player == 'red', time.time())
    wall = time.time() - t0
    current, peak = tracemalloc.get_traced_memory()
    snap = tracemalloc.take_snapshot()
    tracemalloc.stop()

    sites = []
    for s in snap.statistics('lineno')[:25]:
        f = s.traceback[0]
        if 'mini_chess.py' in f.filename:
            sites.append({'line': f.lineno, 'size': s.size, 'count': s.count})
    print('%s depth=%d value=%s nodes=%d wall=%.3fs' % (pid, depth, v, g.nodes_searched, wall))
    print('  traced current=%d peak=%d bytes' % (current, peak))
    print('  counters=%s' % stats)
    print('  top_py_sites=%s' % [(x['line'], x['size'], x['count']) for x in sites[:12]])
    return {'pid': pid, 'depth': depth, 'value': v, 'nodes': g.nodes_searched,
            'wall': round(wall, 6), 'traced_current': current, 'traced_peak': peak,
            'counters': stats, 'top_py_sites': sites}


print('=== STAGE 0B ALLOCATION RESIDUAL ===')
print('python=%s impl=%s head=%s depth=%d'
      % (sys.version.split()[0], sys.implementation.name, C.git_head(), DEPTH))
h_before = hashes()
print('HASHES_BEFORE %s' % h_before)

PY = C.load_module('mini_chess')
all_pos = C.gen_positions()
positions = [p for p in all_pos if p[0] in POS_IDS]
oracle_ok = (len(positions) == len(POS_IDS)
             and positions[1][1] == KNOWN_SEQS[0]
             and positions[2][1] == KNOWN_SEQS[1])
print('GATE_POSITION_ORACLE match_known=%s ids=%s'
      % (oracle_ok, [p[0] for p in positions]))

runs = []
for pid, spec in positions:
    g = C.fresh(PY)
    C.prepare(g, spec)
    runs.append(measure(g, pid, DEPTH))

h_after = hashes()
unchanged = (h_before == h_after)
print('HASHES_AFTER %s' % h_after)
print('PRODUCTION_UNCHANGED=%s' % unchanged)
print('NOTE: monkeypatch is in-memory only; no production file touched')
print('DONE')

C.write_json(os.path.join(C.ROOT, 'data', '_bb_alloc.json'), {
    'python': sys.version.split()[0], 'depth': DEPTH,
    'gate_position_oracle_match': oracle_ok, 'runs': runs,
    'hashes_before': h_before, 'hashes_after': h_after,
    'production_unchanged': unchanged,
})
sys.exit(0 if unchanged and oracle_ok else 1)
