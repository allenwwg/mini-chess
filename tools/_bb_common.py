"""Shared helpers for Stage 0B isolated QA diagnostics.

Read-only w.r.t. production: reads modules/files only; writes diagnostics
under tools/_bb_*.out and data/*.json. ASCII-only console output, line-buffered
dual logging, identity helpers, deterministic position generation, and
perft/divide with built-in make/undo state restoration check.
"""
import os
import sys
import io
import json
import random
import hashlib
import datetime
import contextlib
import importlib.util

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

# Frozen production identity (tools/_cython_base_lineage.txt, 2026-12-01).
# 2026-12-02 re-freeze: flying-general / pin legality fix applied to all three
# move-generation entry points (mini_chess.py, mini_chess_cy.pyx, evalmerged).
PROD_HASHES = {
    'mini_chess.py': 'b692c39e',
    'mini_chess_cy.pyx': '2a058ba8',
    'mini_chess_cy.cp312-win_amd64.pyd': '0b51a514',
    'mini_chess_cy_base.cp312-win_amd64.pyd': 'ec11fe69',
    'setup_cython.py': '5b0c293d',
    'build_cython.bat': '2ba65aa7',
}

BASE_SEED = 20261121
PLIES = [6, 8, 10, 12, 14]
N_MID = 10


class AsciiOut(object):
    def __init__(self, stream):
        self.stream = stream

    def write(self, text):
        if text:
            self.stream.write(text.encode('ascii', 'replace').decode('ascii'))

    def flush(self):
        self.stream.flush()


class Tee(object):
    def __init__(self, streams):
        self.streams = streams

    def write(self, text):
        for s in self.streams:
            s.write(text)
            s.flush()

    def flush(self):
        for s in self.streams:
            s.flush()


def install_ascii(out_path=None):
    real = sys.stdout
    streams = [AsciiOut(real)]
    if out_path:
        d = os.path.dirname(out_path)
        if d and not os.path.isdir(d):
            os.makedirs(d)
        streams.append(open(out_path, 'w', encoding='ascii', errors='replace'))
    sys.stdout = Tee(streams)
    return real


def sha8(path):
    try:
        h = hashlib.sha256()
        with open(path, 'rb') as fh:
            for chunk in iter(lambda: fh.read(1 << 20), b''):
                h.update(chunk)
        return h.hexdigest()[:8]
    except OSError:
        return 'NA'


def fmt_time(path):
    try:
        return datetime.datetime.fromtimestamp(os.path.getmtime(path)).strftime('%Y-%m-%d %H:%M:%S')
    except OSError:
        return 'NA'


def load_module(name, path=None):
    with contextlib.redirect_stdout(io.StringIO()):
        if path:
            spec = importlib.util.spec_from_file_location(name, path)
            mod = importlib.util.module_from_spec(spec)
            sys.modules[name] = mod
            spec.loader.exec_module(mod)
            return mod
        __import__(name)
        return sys.modules[name]


def fresh(mod):
    with contextlib.redirect_stdout(io.StringIO()):
        g = mod.ChineseChess()
    for flag in ('use_opening_book', 'use_pro_book', 'use_endgame_book'):
        try:
            setattr(g, flag, False)
        except Exception:
            pass
    for flag in ('OPENING_BOOK_AVAILABLE', 'PRO_BOOK_AVAILABLE', 'EGTB_AVAILABLE'):
        try:
            setattr(type(g), flag, False)
        except Exception:
            pass
    return g


def board_str(g):
    return '|'.join(''.join(row) for row in g.board)


def state_snapshot(g):
    return (
        board_str(g),
        g.current_player,
        int(g.get_zobrist_key()),
        len(getattr(g, 'move_history', []) or []),
        len(getattr(g, 'position_history', []) or []),
        len(getattr(g, 'check_history', []) or []),
        int(getattr(g, 'halfmove_clock', -1)),
    )


def set_board(g, pieces, side='red'):
    g.board = [['.' for _ in range(9)] for _ in range(10)]
    for (r, c), p in pieces.items():
        g.board[r][c] = p
    g.current_player = side
    g.move_history = []
    g.position_history = []
    g.check_history = []
    try:
        g.halfmove_history = []
        g.halfmove_clock = 0
    except Exception:
        pass
    try:
        g.recalc_zobrist()
    except Exception:
        pass
    return g


def gen_positions():
    """Deterministic list of (id, spec). Move specs are generated once from
    pure Python so every engine replays the identical sequence; sparse
    endgames use direct board setup (low branching, feasible at depth 5).
    """
    PY = load_module('mini_chess')
    out = [('P00', [])]
    for k in range(N_MID):
        g = fresh(PY)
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
        out.append(('P%02d' % (k + 1), seq))
    endgames = [
        ('E01', {(0, 3): 'K', (9, 5): 'k', (4, 0): 'R', (4, 8): 'r'}),
        ('E02', {(0, 3): 'K', (9, 5): 'k', (3, 0): 'P', (6, 8): 'p'}),
        ('E03', {(0, 3): 'K', (9, 5): 'k', (2, 2): 'H', (7, 6): 'h', (5, 0): 'R', (4, 8): 'r'}),
    ]
    for pid, pieces in endgames:
        out.append((pid, pieces))
    return out


def prepare(g, spec):
    if isinstance(spec, dict):
        return set_board(g, spec, 'red')
    for m in spec:
        g.make_move(m[0], m[1], m[2], m[3], track_check=False)
    return g


def _perft_rec(g, depth):
    if depth <= 0:
        return 1
    moves = g.get_all_legal_moves()
    if depth == 1:
        return len(moves)
    total = 0
    for m in moves:
        cap = g.make_move(m[0], m[1], m[2], m[3], track_check=False)
        total += _perft_rec(g, depth - 1)
        g.undo_move(m[0], m[1], m[2], m[3], cap)
    return total


def divide(g, depth):
    """Return (divide_dict, root_move_list) with make/undo state check."""
    before = state_snapshot(g)
    root = []
    for m in g.get_all_legal_moves():
        root.append((int(m[0]), int(m[1]), int(m[2]), int(m[3])))
    result = {}
    for m in root:
        cap = g.make_move(m[0], m[1], m[2], m[3], track_check=False)
        result[m] = 1 if depth <= 1 else _perft_rec(g, depth - 1)
        g.undo_move(m[0], m[1], m[2], m[3], cap)
    after = state_snapshot(g)
    if before != after:
        raise RuntimeError('MAKE_UNDO_STATE_MISMATCH before=%r after=%r' % (before, after))
    return result, root


def write_json(path, obj):
    d = os.path.dirname(path)
    if d and not os.path.isdir(d):
        os.makedirs(d)
    with open(path, 'w', encoding='utf-8') as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=1, sort_keys=True)
        fh.write('\n')


def git_head():
    try:
        import subprocess
        r = subprocess.run(['git', 'rev-parse', '--short', 'HEAD'], cwd=ROOT,
                           capture_output=True, text=True)
        return r.stdout.strip() if r.returncode == 0 else 'NA'
    except Exception:
        return 'NA'
