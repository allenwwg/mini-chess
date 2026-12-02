"""Build S2 M2a candidate (static pregenerated attack/move tables) as an isolated extension.

Module name MUST equal the .pyd filename stem (CONTRACT_MODULE_NAME gate):
  mini_chess_cy_s2_m2a -> mini_chess_cy_s2_m2a.cp312-win_amd64.pyd in this dir.

Single explicit target only (R12b): never rebuild gated a3/d10/a4/m1 artifacts.

Usage (run inside exp_bb/s2/):
    python setup_s2_m2a.py build_ext --inplace
or: build_s2_m2a.bat
"""
from setuptools import setup, Extension
from Cython.Build import cythonize

setup(
    name='mini_chess_cy_s2_m2a',
    ext_modules=cythonize(
        [
            Extension('mini_chess_cy_s2_m2a', ['mini_chess_cy_s2_m2a.pyx'], language='c'),
        ],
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
