"""Build Cython hot-path extension for mini_chess.

Usage (from a MSVC-enabled shell):
    python setup_cython.py build_ext --inplace
"""
from setuptools import setup, Extension
from Cython.Build import cythonize

setup(
    name='mini_chess_cy',
    ext_modules=cythonize(
        [
            # Frozen baseline (P0 state): never edited again, used by
            # tools/_diag_cython_phase.py for same-process BASE_VS_OPT A/B.
            Extension('mini_chess_cy_base', ['mini_chess_cy_base.pyx'], language='c'),
            Extension('mini_chess_cy', ['mini_chess_cy.pyx'], language='c'),
        ],
        compiler_directives={
            'language_level': '3',
            # P0: board 是 Python list-of-list，Cython 对它的索引不做 C 级边界消除，
            # 关闭 boundscheck/initializedcheck 对现有语义无影响。
            # wraparound 必须保持 True：实测 Cython 3.3.2 下关掉会让
            # move_history[-1] / positions[-1] 返回错误对象（undo_move 崩溃）。
            'boundscheck': False,
            'wraparound': True,
            'initializedcheck': False,
            'nonecheck': False,
        },
    ),
)
