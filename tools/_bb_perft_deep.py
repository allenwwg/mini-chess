"""G0 Stage 0B: configurable deep perft/divide (PY/CY/BASE cross-engine).

Decision to run d4 was made after the d1-d3 smoke measured P00 d3 = 80062
nodes in 0.106s (pure Python). d5 on startpos (~1.5e8 nodes) is intentionally
left to explicit --positions/--depths selection; endgame d5 is cheap.

Usage: <cp312 python> -u tools/_bb_perft_deep.py --positions P00,P02,P03 --depths 4
Read-only; line-by-line Tee to tools/_bb_perft_deep.out; identity sandwich.
"""
import os
import sys
import time
import argparse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _bb_common as C

ap = argparse.ArgumentParser()
ap.add_argument('--positions', default='P00,P02,P03')
ap.add_argument('--depths', default='4')
ap.add_argument('--tag', default='deep')
args = ap.parse_args()
POS = tuple(x.strip() for x in args.positions.split(',') if x.strip())
DEPS = tuple(int(x) for x in args.depths.split(',') if x.strip())

OUT = os.path.join(C.ROOT, 'tools', '_bb_perft_%s.out' % args.tag)
C.install_ascii(OUT)
OUT_JSON = os.path.join(C.ROOT, 'data', 'bb_perft_%s.json' % args.tag)
MANIFEST = os.path.join(C.ROOT, 'exp_bb', '_bb_run_manifest_%s.json' % args.tag)


def hashes():
    return dict((n, C.sha8(os.path.join(C.ROOT, n))) for n in C.PROD_HASHES)


print('=== G0 / 0B PERFT DEEP (read-only) ===')
print('python=%s impl=%s head=%s positions=%s depths=%s'
      % (sys.version.split()[0], sys.implementation.name, C.git_head(), POS, DEPS))
h_before = hashes()
print('HASHES_BEFORE %s' % h_before)

mods = {
    'PY': (C.load_module('mini_chess'), 'mini_chess.py'),
    'CY': (C.load_module('mini_chess_cy'), 'mini_chess_cy.cp312-win_amd64.pyd'),
    'BASE': (C.load_module('mini_chess_cy_base',
                           os.path.join(C.ROOT, 'mini_chess_cy_base.cp312-win_amd64.pyd')),
             'mini_chess_cy_base.cp312-win_amd64.pyd'),
}
for label, (mod, want) in mods.items():
    path = getattr(mod, '__file__', '?')
    print('IDENT %-5s file=%s sha8=%s %s'
          % (label, path, C.sha8(path),
             'OK' if os.path.basename(path).lower() == want.lower() else 'FAIL'))

all_pos = dict((pid, spec) for pid, spec in C.gen_positions())
rows = []
for pid in POS:
    if pid not in all_pos:
        print('SKIP unknown position %s' % pid)
        continue
    for d in DEPS:
        row = {'pos': pid, 'depth': d, 'counts': {}, 'seconds': {}}
        counts = []
        for label, (mod, _want) in mods.items():
            g = C.fresh(mod)
            C.prepare(g, all_pos[pid])
            t0 = time.time()
            div, root = C.divide(g, d)
            dt = time.time() - t0
            n = sum(div.values())
            row['counts'][label] = n
            row['seconds'][label] = round(dt, 4)
            counts.append(n)
            print('%s d%d %-5s nodes=%-12d %.3fs root_moves=%d'
                  % (pid, d, label, n, dt, len(root)), flush=True)
        row['identical'] = len(set(counts)) == 1
        print('%s d%d CROSS_ENGINE %s' % (pid, d, 'OK' if row['identical'] else 'MISMATCH'))
        rows.append(row)

h_after = hashes()
unchanged = (h_before == h_after)
mismatch = sum(1 for r in rows if not r['identical'])
print('HASHES_AFTER %s' % h_after)
print('IDENTITY_SANDWICH %s' % ('PASS' if unchanged else 'FAIL'))
print('SUMMARY rows=%d mismatches=%d' % (len(rows), mismatch))
print('[RESULT] %s' % ('PASS' if unchanged and mismatch == 0 else 'FAIL'))

doc = {'phase': '0B', 'artifact': 'perft_divide_deep', 'positions': POS,
       'depths': DEPS, 'python': sys.version.split()[0], 'head': C.git_head(),
       'hashes_before': h_before, 'hashes_after': h_after,
       'identity_sandwich': unchanged, 'results': rows, 'mismatches': mismatch}
C.write_json(OUT_JSON, doc)
C.write_json(MANIFEST, dict(doc, command='<cp312 python> -u tools/_bb_perft_deep.py '
                           '--positions %s --depths %s' % (','.join(POS), ','.join(map(str, DEPS)))))
print('WROTE %s' % OUT_JSON)
print('WROTE %s' % MANIFEST)
sys.exit(0 if unchanged and mismatch == 0 else 1)
