"""Build ONE S2 candidate as an isolated extension (R12b: a build must cover only
the explicit target -- gated artifacts must never be rebuilt implicitly).

Usage (from a MSVC-enabled shell, run inside exp_bb/s2/):
    python setup_s2.py <module_name> build_ext --inplace
e.g. python setup_s2.py mini_chess_cy_s2_a4 build_ext --inplace
"""
import os
import sys
from setuptools import setup, Extension
from Cython.Build import cythonize

HERE = os.path.dirname(os.path.abspath(__file__))

# First non-flag arg = target module name (single target only, no glob).
target = None
rest = [sys.argv[0]]
for a in sys.argv[1:]:
    if target is None and not a.startswith('-'):
        target = a
    else:
        rest.append(a)
if target is None:
    raise SystemExit('usage: python setup_s2.py <module_name> build_ext --inplace '
                     '(single target only; R12b forbids full rebuild)')
sys.argv = rest
pyx = os.path.join(HERE, target + '.pyx')
if not os.path.isfile(pyx):
    raise SystemExit('missing source: %s' % pyx)

setup(
    name=target,
    ext_modules=cythonize(
        [Extension(target, [target + '.pyx'], language='c')],
        compiler_directives={
            'language_level': '3',
            # Same directives as production setup_cython.py (P0 state):
            'boundscheck': False,
            'wraparound': True,
            'initializedcheck': False,
            'nonecheck': False,
        },
    ),
)
