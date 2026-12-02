"""Isolated S1a build: two NEW Extension names, real rebuild, no byte-copy pyd.

Directives mirror production setup_cython.py exactly (wraparound stays True).
"""
from setuptools import setup, Extension
from Cython.Build import cythonize

setup(
    name='mini_chess_cy_s1a',
    ext_modules=cythonize(
        [
            Extension('mini_chess_cy_s1a_base', ['mini_chess_cy_s1a_base.pyx'], language='c'),
            Extension('mini_chess_cy_s1a', ['mini_chess_cy_s1a.pyx'], language='c'),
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
