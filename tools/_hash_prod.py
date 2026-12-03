import sys, os, hashlib
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _bb_common as C
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

print('== PROD_HASHES keys (as the gate looks them up) ==')
for name, old in C.PROD_HASHES.items():
    p = os.path.join(ROOT, name)
    if os.path.exists(p):
        print('  %-28s EXISTS  old=%s new=%s' % (name, old, C.sha8(p)))
    else:
        print('  %-28s MISSING old=%s' % (name, old))

print('== versioned pyd files at root ==')
for f in sorted(os.listdir(ROOT)):
    if f.startswith('mini_chess_cy') and f.endswith('.pyd') and 'pre_' not in f and '.old' not in f and 'arch' not in f:
        print('  %-45s %s' % (f, C.sha8(os.path.join(ROOT, f))))
