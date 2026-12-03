"""G0 production lock (Stage 0B): frozen artifact hashes, git diff, module identity.

Read-only. Compares the 6 frozen production artifacts against the lineage
constants, checks no tracked Python change touches mini_chess.py, and verifies
the loaded PY / CY / BASE modules resolve to the canonical files with fresh
.pyd >= .pyx mtime. ASCII output, line-buffered to tools/_bb_prod_lock.out.

Usage: <cp312 python> -u tools/_bb_prod_lock.py
"""
import os
import sys
import subprocess

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _bb_common as C

OUT = os.path.join(C.ROOT, 'tools', '_bb_prod_lock.out')
JSON_OUT = os.path.join(C.ROOT, 'data', '_bb_prod_lock.json')
C.install_ascii(OUT)

print('=== G0 PRODUCTION LOCK (Stage 0B, read-only) ===')
print('python=%s impl=%s head=%s' % (sys.version.split()[0],
                                     sys.implementation.name, C.git_head()))

ok = True
hash_rows = []
for name, expected in sorted(C.PROD_HASHES.items()):
    path = os.path.join(C.ROOT, name)
    got = C.sha8(path)
    good = (got == expected)
    ok = ok and good
    hash_rows.append({'file': name, 'expected': expected, 'got': got, 'ok': good})
    print('HASH %-44s expected=%s got=%s %s'
          % (name, expected, got, 'OK' if good else 'FAIL'))

try:
    work = subprocess.run(['git', 'diff', '--name-only'], cwd=C.ROOT,
                          capture_output=True, text=True)
    staged = subprocess.run(['git', 'diff', '--cached', '--name-only'], cwd=C.ROOT,
                            capture_output=True, text=True)
    names = set()
    for r in (work, staged):
        if r.returncode == 0:
            for line in r.stdout.splitlines():
                line = line.strip()
                if line:
                    names.add(line.replace('\\', '/'))
    changed_py = sorted(p for p in names if p.endswith('.py'))
    prod_dirty = any(p.endswith('mini_chess.py') for p in changed_py)
    print('GIT changed_tracked_py=%d prod_dirty=%s'
          % (len(changed_py), 'YES' if prod_dirty else 'NO'))
    if changed_py:
        print('GIT changed: %s' % ', '.join(changed_py))
    if prod_dirty:
        ok = False
    git_rows = changed_py
except Exception as exc:  # noqa: BLE001
    print('GIT unavailable: %r' % (exc,))
    git_rows = []

ident_rows = []
try:
    PY = C.load_module('mini_chess')
    CY = C.load_module('mini_chess_cy')
    BASE = C.load_module('mini_chess_cy_base',
                         os.path.join(C.ROOT, 'mini_chess_cy_base.cp312-win_amd64.pyd'))
    expect = {
        'PY': ('mini_chess', 'mini_chess.py'),
        'CY': ('mini_chess_cy', 'mini_chess_cy.cp312-win_amd64.pyd'),
        'BASE': ('mini_chess_cy_base', 'mini_chess_cy_base.cp312-win_amd64.pyd'),
    }
    mods = {'PY': PY, 'CY': CY, 'BASE': BASE}
    for label, mod in mods.items():
        path = getattr(mod, '__file__', '?')
        base = os.path.basename(path)
        want = expect[label][1]
        good = base.lower() == want.lower()
        ident_rows.append({'label': label, 'file': path, 'sha8': C.sha8(path),
                           'mtime': C.fmt_time(path), 'ok': good})
        print('IDENT %-5s file=%s sha8=%s mtime=%s %s'
              % (label, path, C.sha8(path), C.fmt_time(path),
                 'OK' if good else 'FAIL'))
        ok = ok and good
    pyd = getattr(CY, '__file__', '')
    pyx = os.path.join(C.ROOT, 'mini_chess_cy.pyx')
    fresh_ok = (os.path.isfile(pyd) and os.path.isfile(pyx) and
                os.path.getmtime(pyd) >= os.path.getmtime(pyx))
    print('IDENT opt .pyd mtime >= .pyx mtime: %s' % ('OK' if fresh_ok else 'STALE'))
    ok = ok and fresh_ok
except Exception as exc:  # noqa: BLE001
    print('IDENT LOAD FAIL: %r' % (exc,))
    ok = False

doc = {'head': C.git_head(), 'hashes': hash_rows, 'changed_tracked_py': git_rows,
       'identity': ident_rows, 'ok': bool(ok)}
C.write_json(JSON_OUT, doc)
print('WROTE %s' % JSON_OUT)
print('[G0] PROD_LOCK %s' % ('PASS' if ok else 'FAIL'))
sys.exit(0 if ok else 1)
