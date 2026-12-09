"""Setuptools 脚本：编译 engines/s2 的 R6 引擎扩展（单一目标）。

取代旧的 ``exp_bb/s2/setup_s2.py <module>`` —— 那个脚本要配合写死绝对路径的
``build_s2*.bat`` 使用，换机器就失效。这里不含任何机器相关路径。

直接编译请走同目录的 ``build.py``（会自己找 VS 的 vcvarsall）。
"""
import os

from Cython.Build import cythonize
from setuptools import Extension, setup

HERE = os.path.dirname(os.path.abspath(__file__))
NAME = 'mini_chess_cy_s2_r6'

# 编译选项与旧 exp_bb/s2/setup_s2.py 完全一致，不要随意改动：
# r6 已与 mini_chess.py 做过同体 A/B 验证，改指令会影响可复现性。
COMPILER_DIRECTIVES = {
    'language_level': '3',
    'boundscheck': False,
    'wraparound': True,
    'initializedcheck': False,
    'nonecheck': False,
}

if not os.path.isfile(os.path.join(HERE, NAME + '.pyx')):
    raise SystemExit('missing source: %s.pyx' % NAME)

setup(
    name=NAME,
    ext_modules=cythonize(
        [Extension(NAME, [os.path.join(HERE, NAME + '.pyx')], language='c')],
        compiler_directives=COMPILER_DIRECTIVES,
    ),
)