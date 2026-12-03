"""QA verification: Cython vs CPython semantic + speed (read-only).

Usage (must match the .pyd ABI, cp312 here):
    e:\\works\\stocker\\.venv\\Scripts\\python.exe -u tools/_qa_cython.py

Environment notes (team-lead ruling):
  - Run scripts ONE AT A TIME; launching two Python processes back-to-back
    in one shell once triggered 0xC0000005 (native access violation).
  - Always pass -u (unbuffered). A crash otherwise loses the whole buffered
    stdout, leaving zero diagnostic trace.
  - Official speed judge: per-position median nps -> per-position ratio ->
    median of ratios. NOT a median over pooled positions with different
    baselines (that overestimates the stage increment).
  - wraparound MUST stay True (Cython 3.3.2: False breaks move_history[-1]);
    use_switch is illegal in Cython 3.3.2 and must not appear in setup.

Checks:
  S1 STATIC   - production mini_chess.py untouched (git diff --name-only)
  S2 STEP     - per-ply: legal moves, zobrist (incremental + full recalc),
                evaluate (total + subterms), make/undo restore
  S3 TREE     - fixed-depth alpha_beta value + searched nodes (depth 3 and 4)
  S4 BESTMOVE - root-level fixed-depth best move (depth 3)
  S5 SPEED    - median of repeated fixed-depth searches (depth 4)

All output is ASCII. No production code or .pyx is modified.
"""
import sys
import os
import io
import time
import random
import statistics
import subprocess
import contextlib

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REAL_STDOUT = sys.stdout


class AsciiOut(object):
    """Filter every emitted string to ASCII so GBK console cannot crash."""
    def __init__(self, stream):
        self.stream = stream

    def write(self, text):
        if text:
            self.stream.write(text.encode('ascii', 'replace').decode('ascii'))

    def flush(self):
        self.stream.flush()


sys.stdout = AsciiOut(REAL_STDOUT)
sys.path.insert(0, ROOT)

# Import-time opening/endgame book banners contain non-ASCII; swallow them.
with contextlib.redirect_stdout(io.StringIO()):
    import mini_chess as PY
    try:
        import mini_chess_cy as CY
    except Exception as exc:  # noqa: BLE001 - diagnostic script
        print('IMPORT FAIL mini_chess_cy: %r' % (exc,))
        sys.exit(2)

N_POS = 10
BASE_SEED = 20261121
PLIES = [6, 8, 10, 12, 14]
TREE_DEPTHS = (3, 4)
BEST_DEPTH = 3
SPEED_DEPTH = 4
SPEED_REPS = 3
INF = 10 ** 9

failures = []
n_checks = 0


def record(ok, pos, kind, detail):
    """Count a check and remember mismatches with context."""
    global n_checks
    n_checks += 1
    if not ok:
        failures.append((pos, kind, detail))


# --------------------------------------------------------------------------
# S1 static: production file must be untouched
# --------------------------------------------------------------------------
def static_check():
    print('[STATIC] python=%s' % sys.version.split()[0])
    try:
        work = subprocess.run(['git', 'diff', '--name-only'], cwd=ROOT,
                              capture_output=True, text=True)
        staged = subprocess.run(['git', 'diff', '--cached', '--name-only'], cwd=ROOT,
                                capture_output=True, text=True)
        names = set()
        for r in (work, staged):
            if r.returncode == 0:
                for line in r.stdout.splitlines():
                    line = line.strip()
                    if line:
                        names.add(line)
        tracked_py = sorted(p for p in names
                            if p.endswith('.py') and p != 'tools/_qa_cython.py')
        ok = (len(tracked_py) == 0)
        record(ok, 'STATIC', 'TRACKED_PY_CHANGED', tracked_py)
        print('[STATIC] tracked python changes: %d -> %s'
              % (len(tracked_py), 'PASS' if ok else 'FAIL'))
        if tracked_py:
            print('[STATIC] changed: %s' % ', '.join(tracked_py))
        # Explicitly confirm the production engine file is clean.
        prod_dirty = any(p.replace('\\', '/').endswith('mini_chess.py')
                         for p in tracked_py)
        record(not prod_dirty, 'STATIC', 'MINI_CHESS_DIRTY', prod_dirty)
        print('[STATIC] mini_chess.py unchanged: %s' % ('PASS' if not prod_dirty else 'FAIL'))
        # Show full diff stat for audit (ASCII-filtered).
        st = subprocess.run(['git', 'diff', '--stat'], cwd=ROOT,
                            capture_output=True, text=True)
        stat = st.stdout.strip().splitlines() if st.returncode == 0 else []
        print('[STATIC] git diff --stat lines=%d (Cython files are untracked -> expected)'
              % len(stat))
    except Exception as exc:  # noqa: BLE001
        print('[STATIC] git unavailable: %r' % (exc,))
        record(True, 'STATIC', 'GIT_SKIP', 'git unavailable')


# --------------------------------------------------------------------------
# Random position generation (deterministic, fixed seed)
# --------------------------------------------------------------------------
def new_engine(mod):
    """Construct engine while swallowing opening/endgame book banners."""
    with contextlib.redirect_stdout(io.StringIO()):
        return mod.ChineseChess()


def gen_positions():
    seqs = []
    for k in range(N_POS):
        g = new_engine(PY)
        g.use_opening_book = False
        g.use_pro_book = False
        g.use_endgame_book = False
        random.seed(BASE_SEED + k)
        n = PLIES[k % len(PLIES)]
        seq = []
        for _ in range(n):
            mv = g.get_all_legal_moves()
            if not mv:
                break
            m = mv[random.randrange(len(mv))]
            seq.append((int(m[0]), int(m[1]), int(m[2]), int(m[3])))
            g.make_move(m[0], m[1], m[2], m[3], track_check=False)
        seqs.append(seq)
    return seqs


def fresh(mod):
    g = new_engine(mod)
    g.use_opening_book = False
    g.use_pro_book = False
    g.use_endgame_book = False
    return g


def board_str(g):
    return '|'.join(''.join(row) for row in g.board)


def eval_snapshot(g):
    """evaluate board total plus every independently callable subterm."""
    am = g._build_attack_maps()
    return (
        g.evaluate_board(),
        g.evaluate_king_safety('red'),
        g.evaluate_king_safety('black'),
        g.evaluate_threats(am),
        g.evaluate_center_control(am),
        g.evaluate_rook_positioning(),
        g.evaluate_connected_rooks(),
        g.evaluate_passed_pawns(),
        g.evaluate_piece_coordination(),
        g.evaluate_pawn_structure(),
    )


# --------------------------------------------------------------------------
# S2 step-by-step replay comparison
# --------------------------------------------------------------------------
def replay_compare(seq, pos_id):
    gp, gc = fresh(PY), fresh(CY)
    for step, m in enumerate(seq):
        lp = sorted(tuple(x) for x in gp.get_all_legal_moves())
        lc = sorted(tuple(x) for x in gc.get_all_legal_moves())
        record(lp == lc, pos_id, 'LEGAL_MOVES', (step, lp, lc))

        ep, ec = eval_snapshot(gp), eval_snapshot(gc)
        record(ep == ec, pos_id, 'EVAL', (step, ep, ec))

        kp0, kc0 = gp.get_zobrist_key(), gc.get_zobrist_key()
        record(kp0 == kc0, pos_id, 'KEY_BEFORE', (step, kp0, kc0))

        cap_p = gp.make_move(m[0], m[1], m[2], m[3], track_check=False)
        cap_c = gc.make_move(m[0], m[1], m[2], m[3], track_check=False)
        record(cap_p == cap_c, pos_id, 'CAPTURED', (step, cap_p, cap_c))

        kp1, kc1 = gp.get_zobrist_key(), gc.get_zobrist_key()
        record(kp1 == kc1, pos_id, 'KEY_AFTER', (step, kp1, kc1))
        fp, fc = gp.recalc_zobrist(), gc.recalc_zobrist()
        record(fp == kp1, pos_id, 'FULL_KEY_PY', (step, kp1, fp))
        record(fc == kc1, pos_id, 'FULL_KEY_CY', (step, kc1, fc))

        gp.undo_move(m[0], m[1], m[2], m[3], cap_p)
        gc.undo_move(m[0], m[1], m[2], m[3], cap_c)
        record(gp.get_zobrist_key() == gc.get_zobrist_key(), pos_id,
               'UNDO_KEY', (step, gp.get_zobrist_key(), gc.get_zobrist_key()))
        record(board_str(gp) == board_str(gc), pos_id,
               'UNDO_BOARD', (step, board_str(gp), board_str(gc)))
        # Re-apply so both engines end at the post-sequence position.
        gp.make_move(m[0], m[1], m[2], m[3], track_check=False)
        gc.make_move(m[0], m[1], m[2], m[3], track_check=False)

    lp = sorted(tuple(x) for x in gp.get_all_legal_moves())
    lc = sorted(tuple(x) for x in gc.get_all_legal_moves())
    record(lp == lc, pos_id, 'FINAL_LEGAL', (lp, lc))
    record(board_str(gp) == board_str(gc), pos_id, 'FINAL_BOARD',
           (board_str(gp), board_str(gc)))
    record(gp.current_player == gc.current_player, pos_id, 'FINAL_SIDE',
           (gp.current_player, gc.current_player))
    return gp, gc


# --------------------------------------------------------------------------
# S3/S4 search comparisons
# --------------------------------------------------------------------------
def reset_search(g):
    g.transposition_table = {}
    g.killer_moves = [[None, None] for _ in range(g.max_ply)]
    g.history_table = {}
    g.search_generation = 0
    g.nodes_searched = 0
    g.thinking_time = 300
    g._effective_time_limit = 300
    g.stop_requested = False


def tree_probe(g, depth):
    reset_search(g)
    t0 = time.time()
    v = g.alpha_beta_search(depth, -INF, INF,
                            g.current_player == 'red', t0)
    return v, g.nodes_searched, time.time() - t0


def best_move_probe(g, depth):
    reset_search(g)
    t0 = time.time()
    moves = g.get_all_legal_moves()
    if not moves:
        return None, None, 0
    is_red = (g.current_player == 'red')
    best_v = -INF if is_red else INF
    best_m = None
    for m in moves:
        cap = g.make_move(m[0], m[1], m[2], m[3], track_check=False)
        v = g.alpha_beta_search(depth - 1, -INF, INF,
                                g.current_player == 'red', t0)
        g.undo_move(m[0], m[1], m[2], m[3], cap)
        if (is_red and v > best_v) or (not is_red and v < best_v):
            best_v, best_m = v, tuple(int(x) for x in m)
    return best_m, best_v, g.nodes_searched


def search_compare(gp, gc, pos_id):
    for depth in TREE_DEPTHS:
        vp, np_, dp = tree_probe(gp, depth)
        vc, nc, dc = tree_probe(gc, depth)
        record(vp == vc, pos_id, 'TREE_VALUE_d%d' % depth, (vp, vc))
        record(np_ == nc, pos_id, 'TREE_NODES_d%d' % depth, (np_, nc))
        print('[%s] TREE d%d value PY=%s CY=%s nodes PY=%d CY=%d %s'
              % (pos_id, depth, vp, vc, np_, nc,
                 'OK' if (vp == vc and np_ == nc) else 'MISMATCH'))
    mp, vp, nmp = best_move_probe(gp, BEST_DEPTH)
    mc, vc, nmc = best_move_probe(gc, BEST_DEPTH)
    record(mp == mc, pos_id, 'BEST_MOVE', (mp, mc))
    record(vp == vc, pos_id, 'BEST_VALUE', (vp, vc))
    record(nmp == nmc, pos_id, 'BEST_NODES', (nmp, nmc))
    print('[%s] BEST d%d move PY=%s CY=%s value PY=%s CY=%s nodes PY=%d CY=%d %s'
          % (pos_id, BEST_DEPTH, mp, mc, vp, vc, nmp, nmc,
             'OK' if (mp == mc and vp == vc and nmp == nmc) else 'MISMATCH'))


# --------------------------------------------------------------------------
# S5 speed median
# --------------------------------------------------------------------------
def speed_check():
    gp, gc = fresh(PY), fresh(CY)
    tp, tc = [], []
    for r in range(SPEED_REPS):
        order = (('PY', gp, tp), ('CY', gc, tc)) if r % 2 == 0 else \
                (('CY', gc, tc), ('PY', gp, tp))
        for label, g, bucket in order:
            _, _, dt = tree_probe(g, SPEED_DEPTH)
            bucket.append(dt)
        print('[SPEED] rep%d py=%.3fs cy=%.3fs' % (r, tp[-1], tc[-1]))
    mp, mc = statistics.median(tp), statistics.median(tc)
    print('[SPEED] depth=%d median py=%.3fs cy=%.3fs speedup=%.2fx'
          % (SPEED_DEPTH, mp, mc, mp / mc if mc > 0 else 0.0))


# --------------------------------------------------------------------------
def main():
    global seqs_global
    print('=== QA CYTHON VERIFICATION (read-only) ===')
    static_check()
    seqs = gen_positions()
    seqs_global = seqs
    print('[POSGEN] n=%d seed=%d plies=%s' % (N_POS, BASE_SEED, PLIES))
    for i, seq in enumerate(seqs):
        pid = 'P%02d' % i
        print('[%s] plies=%d seq=%s' % (pid, len(seq), seq))
        gp, gc = replay_compare(seq, pid)
        search_compare(gp, gc, pid)
    speed_check()

    print('--- SUMMARY ---')
    print('checks=%d mismatches=%d' % (n_checks, len(failures)))
    if failures:
        for pos, kind, detail in failures[:20]:
            print('MISMATCH %s %s detail=%r' % (pos, kind, detail))
        # smallest reproduction: first failing position and its exact move list
        bad_pos = failures[0][0]
        if bad_pos in seqs_by_id():
            print('MINREPRO seed=%d pos=%s seq=%s'
                  % (BASE_SEED, bad_pos, seqs_by_id()[bad_pos]))
        print('[RESULT] FAIL')
        sys.exit(1)
    print('[RESULT] PASS')
    sys.exit(0)


def seqs_by_id():
    return {'P%02d' % i: s for i, s in enumerate(seqs_global)}


# populated in main via global reference
seqs_global = []

if __name__ == '__main__':
    main()
