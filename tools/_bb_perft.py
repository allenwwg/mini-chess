"""0B / G0 perft baseline (read-only): legal-move leaf counts across PY/CY/BASE.

Establishes the bit-exact move-generation oracle used later by S2 bitboard.
Writes only: tools/_bb_perft.out, data/bb_perft.json, exp_bb/_bb_run_manifest.json.
No production file, linege record, setup or bat is modified. No compile is done.

Run: python -u tools/_bb_perft.py   (one process at a time)
All output ASCII-filtered for the GBK console.
"""
import sys
import os
import io
import time
import json
import random
import hashlib
import contextlib

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REAL_STDOUT = sys.stdout


class AsciiOut(object):
    def __init__(self, stream):
        self.stream = stream

    def write(self, text):
        if text:
            self.stream.write(text.encode('ascii', 'replace').decode('ascii'))

    def flush(self):
        self.stream.flush()


sys.stdout = AsciiOut(REAL_STDOUT)
sys.path.insert(0, ROOT)

with contextlib.redirect_stdout(io.StringIO()):
    import mini_chess as PY
    import mini_chess_cy as CY
    import mini_chess_cy_base as BASE

INF = 10 ** 9
OUT = os.path.join(ROOT, 'tools', '_bb_perft.out')
DATA = os.path.join(ROOT, 'data', 'bb_perft.json')
MANIFEST = os.path.join(ROOT, 'exp_bb', '_bb_run_manifest.json')
BASE_SEED = 20261201


def fresh(mod):
    with contextlib.redirect_stdout(io.StringIO()):
        g = mod.ChineseChess()
    g.use_opening_book = False
    g.use_pro_book = False
    g.use_endgame_book = False
    return g


def make_pos(mod, seq):
    g = fresh(mod)
    for m in seq:
        g.make_move(m[0], m[1], m[2], m[3], track_check=False)
    return g


def perft(g, depth):
    if depth == 0:
        return 1
    moves = g.get_all_legal_moves()
    if depth == 1:
        return len(moves)
    total = 0
    for m in moves:
        cap = g.make_move(m[0], m[1], m[2], m[3], track_check=False)
        total += perft(g, depth - 1)
        g.undo_move(m[0], m[1], m[2], m[3], cap)
    return total


def gen_positions():
    """Deterministic positions; return list of (label, seq, depths)."""
    out = [('INIT', [], (1, 2, 3))]
    for k in range(3):
        g = fresh(PY)
        random.seed(BASE_SEED + k)
        seq = []
        for _ in range(6 + 2 * k):
            mv = g.get_all_legal_moves()
            if not mv:
                break
            m = mv[random.randrange(len(mv))]
            seq.append((int(m[0]), int(m[1]), int(m[2]), int(m[3])))
            g.make_move(m[0], m[1], m[2], m[3], track_check=False)
        out.append((' MID%d' % k, seq, (1, 2)))
    return out


def file_hash(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()[:16]


def main():
    lines = []

    def emit(s):
        lines.append(str(s))
        print(s, flush=True)

    emit('=== 0B / G0 PERFT BASELINE (read-only) ===')
    mods = [('PY', PY), ('CY', CY), ('BASE', BASE)]
    for label, mod in mods:
        emit('MODULE %-4s file=%s' % (label, getattr(mod, '__file__', '?')))

    positions = gen_positions()
    results = []
    mismatch = 0
    for label, seq, depths in positions:
        emit('POS %s seq=%s' % (label, seq))
        for depth in depths:
            row = {'pos': label.strip(), 'depth': depth, 'counts': {}, 'sec': {}}
            for mlabel, mod in mods:
                g = make_pos(mod, seq)
                t0 = time.time()
                n = perft(g, depth)
                dt = time.time() - t0
                row['counts'][mlabel] = n
                row['sec'][mlabel] = round(dt, 4)
                emit('  %s d%d %-4s nodes=%-10d %.3fs' % (label, depth, mlabel, n, dt))
            vals = list(row['counts'].values())
            ok = len(set(vals)) == 1
            if not ok:
                mismatch += 1
            row['identical'] = ok
            emit('  %s d%d cross-engine %s' % (label, depth, 'OK' if ok else 'MISMATCH'))
            results.append(row)

    emit('--- SUMMARY ---')
    emit('perft rows=%d mismatches=%d' % (len(results), mismatch))

    manifest = {
        'phase': '0B',
        'purpose': 'G0 perft baseline / S2 move-gen oracle',
        'python': sys.version.split()[0],
        'production_hashes_sha256_16': {
            'mini_chess.py': file_hash(os.path.join(ROOT, 'mini_chess.py')),
            'mini_chess_cy.pyx': file_hash(os.path.join(ROOT, 'mini_chess_cy.pyx')),
            'mini_chess_cy.pyd': file_hash(os.path.join(ROOT, 'mini_chess_cy.cp312-win_amd64.pyd')),
            'mini_chess_cy_base.pyd': file_hash(os.path.join(ROOT, 'mini_chess_cy_base.cp312-win_amd64.pyd')),
            'setup_cython.py': file_hash(os.path.join(ROOT, 'setup_cython.py')),
            'build_cython.bat': file_hash(os.path.join(ROOT, 'build_cython.bat')),
            'engine_selector.py': file_hash(os.path.join(ROOT, 'engine_selector.py')),
        },
        'results': results,
    }
    os.makedirs(os.path.dirname(DATA), exist_ok=True)
    os.makedirs(os.path.dirname(MANIFEST), exist_ok=True)
    with open(DATA, 'w', encoding='utf-8') as f:
        json.dump({'results': results, 'mismatch': mismatch}, f, indent=2)
    with open(MANIFEST, 'w', encoding='utf-8') as f:
        json.dump(manifest, f, indent=2)
    with open(OUT, 'w', encoding='ascii', errors='replace') as f:
        f.write('\n'.join(lines) + '\n')
    emit('WROTE %s' % DATA)
    emit('WROTE %s' % MANIFEST)
    emit('[RESULT] %s' % ('PASS' if mismatch == 0 else 'FAIL'))


if __name__ == '__main__':
    main()
