"""pytest 引导：把仓库根目录加入 ``sys.path``。

``tests/`` 下的用例直接 import 根目录模块（``mini_chess`` / ``classic_book`` /
``cn_notation`` ...）。单独运行某个文件时（``python tests/test_regression.py``）
靠各文件自己的 ``sys.path`` 引导；这里只负责 pytest 收集阶段。
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)