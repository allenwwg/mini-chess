import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from mini_chess import ChineseChess

tables = ChineseChess().get_position_tables()
order = 'KABRHCP'
out = [
    '/* Generated from mini_chess.py get_position_tables(). Do not edit by hand. */',
    'static const int PST[8][10][9] = {',
    '    { /* 0 unused */',
]
for r in range(10):
    out.append('        {' + ','.join('0' for _ in range(9)) + '},')
out.append('    },')
for idx, ch in enumerate(order, 1):
    out.append('    { /* %d %s */' % (idx, ch))
    for r in range(10):
        out.append('        {' + ','.join(str(v) for v in tables[ch][r]) + '},')
    out.append('    },')
out.append('};')

path = os.path.join(os.path.dirname(__file__), 'pst.h')
with open(path, 'w') as f:
    f.write('\n'.join(out) + '\n')
print('wrote', path)
