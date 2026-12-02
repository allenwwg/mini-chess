"""Build S2 D10 candidate (TT fixed-size array) as an isolated extension.

Module name MUST equal the .pyd filename stem (CONTRACT_MODULE_NAME gate):
  mini_chess_cy_s2_d10 -> mini_chess_cy_s2_d10.cp312-win_amd64.pyd in this dir.

Usage (from a MSVC-enabled shell, run inside exp_bb/s2/):
    python setup_s2_d10.py build_ext --inplace
or: build_s2_d10.bat
"""
from setuptools import setup, Extension
from Cython.Build import cythonize

setup(
    name='mini_chess_cy_s2_d10',
    ext_modules=cythonize(
        [
            Extension('mini_chess_cy_s2_d10', ['mini_chess_cy_s2_d10.pyx'], language='c'),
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
