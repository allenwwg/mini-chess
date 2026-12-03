"""G0 Stage 0B: single-process perft/divide d1-d3 smoke across PY/CY/BASE.

Read-only. Uses shared _bb_common helpers (QA-owned API). ASCII output,
line-by-line Tee into tools/_bb_perft_smoke.out, identity sandwich before/after
production hashes. Creates only tools/_bb_perft_smoke.out,
data/bb_perft_smoke.json, exp_bb/_bb_run_manifest.json.

Usage: <cp312 python> -u tools/_bb_perft_smoke.py
"""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _bb_common as C

C.install_ascii(os.path.join(C.ROOT, 'tools', '_bb_perft_smoke.out'))

OUT_JSON = os.path.join(C.ROOT, 'data', 'bb_perft_smoke.json')
MANIFEST = os.path.join(C.ROOT, 'exp_bb', '_bb_run_manifest.json')
SELECT = ('P00', 'P02', 'P03', 'E01', 'E02', 'E03')  # gate-aligned + sparse endgames
DEPTHS = {'P00': (1, 2, 3), 'P02': (1, 2), 'P03': (1, 2),
          'E01': (1, 2), 'E02': (1, 2), 'E03': (1, 2)}


def hashes():
    return dict((n, C.sha8(os.path.join(C.ROOT, n))) for n in C.PROD_HASHES)


print('=== G0 / 0B PERFT-DIVIDE SMOKE (d1-d3, read-only) ===')
print('python=%s impl=%s head=%s' % (sys.version.split()[0],
                                    sys.implementation.name, C.git_head()))
h_before = hashes()
print('HASHES_BEFORE %s' % h_before)

mods = {
    'PY': (C.load_module('mini_chess'), 'mini_chess.py'),
    'CY': (C.load_module('mini_chess_cy'), 'mini_chess_cy.cp312-win_amd64.pyd'),
    'BASE': (C.load_module('mini_chess_cy_base',
                           os.path.join(C.ROOT, 'mini_chess_cy_base.cp312-win_amd64.pyd')),
             'mini_chess_cy_base.cp312-win_amd64.pyd'),
}
ident = {}
for label, (mod, want) in mods.items():
    path = getattr(mod, '__file__', '?')
    ok = os.path.basename(path).lower() == want.lower()
    ident[label] = {'file': path, 'sha8': C.sha8(path), 'ok': ok}
    print('IDENT %-5s file=%s sha8=%s %s' % (label, path, C.sha8(path),
                                           'OK' if ok else 'FAIL'))

all_pos = dict((pid, spec) for pid, spec in C.gen_positions())
pos_list = [p for p in SELECT if p in all_pos]
print('POSITIONS %s' % pos_list)

results = []
divide_detail = []
oracle_ok = (all_pos.get('P02') == [
    (2, 7, 2, 3), (9, 1, 7, 0), (2, 1, 2, 2), (9, 7, 7, 6),
    (2, 3, 4, 3), (9, 8, 7, 8), (0, 1, 2, 0), (6, 6, 5, 6)])
print('GATE_POSITION_ORACLE P02_matches_known_POS1=%s' % oracle_ok)

for pid in pos_list:
    spec = all_pos[pid]
    for d in DEPTHS.get(pid, (1, 2)):
        row = {'pos': pid, 'depth': d, 'counts': {}, 'seconds': {}}
        counts = []
        for label, (mod, _want) in mods.items():
            g = C.fresh(mod)
            C.prepare(g, spec)
            t0 = time.time()
            div, root = C.divide(g, d)
            dt = time.time() - t0
            n = sum(div.values())
            row['counts'][label] = n
            row['seconds'][label] = round(dt, 4)
            counts.append(n)
            print('%s d%d %-5s nodes=%-10d %.3fs root_moves=%d'
                  % (pid, d, label, n, dt, len(root)))
            if pid == 'P00' and d <= 2:
                divide_detail.append({'engine': label, 'depth': d,
                                      'divide': [list(k) + [v] for k, v in div.items()]})
        row['identical'] = len(set(counts)) == 1
        print('%s d%d CROSS_ENGINE %s' % (pid, d, 'OK' if row['identical'] else 'MISMATCH'))
        results.append(row)

h_after = hashes()
unchanged = (h_before == h_after)
print('HASHES_AFTER %s' % h_after)
print('IDENTITY_SANDWICH %s' % ('PASS' if unchanged else 'FAIL'))
ident_ok = all(v['ok'] for v in ident.values())
mismatch = sum(1 for r in results if not r['identical'])
print('SUMMARY rows=%d mismatches=%d identity_ok=%s oracle_ok=%s'
      % (len(results), mismatch, ident_ok, oracle_ok))
print('[RESULT] %s' % ('PASS' if unchanged and ident_ok and oracle_ok and mismatch == 0
                       else 'FAIL'))

C.write_json(OUT_JSON, {
    'python': sys.version.split()[0], 'head': C.git_head(),
    'hashes_before': h_before, 'hashes_after': h_after,
    'identity': ident, 'identity_sandwich': unchanged,
    'gate_position_oracle': oracle_ok, 'results': results,
    'divide_detail': divide_detail, 'mismatches': mismatch,
})
C.write_json(MANIFEST, {
    'phase': '0B', 'artifact': 'perft_divide_smoke_d1_d3',
    'command': '<cp312 python> -u tools/_bb_perft_smoke.py',
    'python': sys.version.split()[0], 'head': C.git_head(),
    'hashes_before': h_before, 'hashes_after': h_after,
    'identity': ident, 'results': results, 'divide_detail': divide_detail,
})
print('WROTE %s' % OUT_JSON)
print('WROTE %s' % MANIFEST)
sys.exit(0 if unchanged and ident_ok and oracle_ok and mismatch == 0 else 1)
