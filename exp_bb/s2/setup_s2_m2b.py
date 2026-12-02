"""Build S2 M2b candidate (incremental occupancy + pregenerated tables) isolated extension.

Module name MUST equal the .pyd filename stem (CONTRACT_MODULE_NAME gate):
  mini_chess_cy_s2_m2b -> mini_chess_cy_s2_m2b.cp312-win_amd64.pyd in this dir.

Single explicit target only (R12b): never rebuild gated a3/d10/a4/m1/m2a artifacts.
"""
from setuptools import setup, Extension
from Cython.Build import cythonize

setup(
    name='mini_chess_cy_s2_m2b',
    ext_modules=cythonize(
        [
            Extension('mini_chess_cy_s2_m2b', ['mini_chess_cy_s2_m2b.pyx'], language='c'),
        ],
        compiler_directives={
            'language_level': '3',
            'boundscheck': False,
            'wraparound': True,
            'initializedcheck': False,
            'nonecheck': False,
        },
    ),
)
