"""Unified engine selector for production entrypoints.

``CHESS_ENGINE`` 的合法取值由 :mod:`engine_registry` 统一定义（单一真源），本模块
只负责在进程启动时**绑定其中一个引擎**，并把 ``ChineseChess`` 等符号导出给
``uci_interface`` / ``play_simple`` / ``play_visual`` 使用。

取值（别名归一后）：

======  ==============================  ==================================
id      模块                            运行时
======  ==============================  ==================================
``py``  ``mini_chess``                  CPython / PyPy 皆可
``cy``  ``mini_chess_cy``               仅 CPython
``evalinc`` ``mini_chess_cy_s2_r6``     仅 CPython，位于 ``engines/s2``
``auto`` 启动时解析：PyPy 上取 ``py``，CPython 上取 ``cy``
======  ==============================  ==================================

非法取值直接抛 :class:`RuntimeError`，**不会静默换成别的引擎**（旧版
``engine_pool`` 就是因此静默回退，导致启动脚本名与实际引擎不符）。
"""
import os
import sys

import engine_registry as ER


def _runtime_name():
    return sys.implementation.name.lower()


def _resolve_mode():
    """读 CHESS_ENGINE 并解析成具体引擎 id；非法即报错。"""
    raw = os.environ.get(ER.ENV_VAR)
    if raw is None or not str(raw).strip():
        # 未设置：与旧版一致走 auto 解析（PyPy -> py，CPython -> cy）
        raw = ER.AUTO
    try:
        return ER.normalize(raw, allow_auto=True, runtime=_runtime_name())
    except ER.UnknownEngineError as exc:
        # 保留历史报错口径：RuntimeError + 明确的候选列表
        raise RuntimeError('Invalid %s: %s' % (ER.ENV_VAR, exc))


_REQUESTED = _resolve_mode()
RUNTIME = _runtime_name()

#: 解析后的具体引擎 id（'auto' 已展开）
MODE = _REQUESTED

_SPEC = ER.ENGINES[MODE]
_MODULE_NAME = _SPEC['module']
_EXTRA_DIR = ER.extra_path(MODE)
if _EXTRA_DIR and _EXTRA_DIR not in sys.path:
    sys.path.insert(0, _EXTRA_DIR)

# 运行时约束：Cython 扩展是按 CPython ABI 编的，PyPy 下必然 import 失败
if MODE != 'py' and RUNTIME != 'cpython':
    raise RuntimeError(
        'CHESS_ENGINE=%s requires CPython, got %s. Run under CPython, or use '
        'CHESS_ENGINE=py (pure Python) / CHESS_ENGINE=auto.' % (MODE, RUNTIME))

try:
    _engine = __import__(_MODULE_NAME)
except Exception as exc:  # pragma: no cover - environment-dependent
    raise RuntimeError(
        'CHESS_ENGINE=%s requires importable %s (%s). '
        'Build the extension with scripts/build.py cython, or pick a different '
        'engine via CHESS_ENGINE.' % (MODE, _MODULE_NAME, exc)) from exc

ENGINE_MODE = MODE
ENGINE_RUNTIME = RUNTIME
ENGINE_MODULE = _engine.__name__
ENGINE_LABEL = '%s/%s' % (MODE, ENGINE_MODULE)

ChineseChess = _engine.ChineseChess
pad_cell = getattr(_engine, 'pad_cell', None)
if pad_cell is None:  # pragma: no cover - both current modules define pad_cell
    def pad_cell(text, width=3):
        s = str(text)
        gap = width - len(s)
        return s if gap <= 0 else ' ' * (gap // 2) + s + ' ' * (gap - gap // 2)

OPENING_BOOK_AVAILABLE = getattr(_engine, 'OPENING_BOOK_AVAILABLE', False)
PRO_BOOK_AVAILABLE = getattr(_engine, 'PRO_BOOK_AVAILABLE', False)
EGTB_AVAILABLE = getattr(_engine, 'EGTB_AVAILABLE', False)


def engine_info():
    return {
        'mode': ENGINE_MODE,
        'runtime': ENGINE_RUNTIME,
        'module': ENGINE_MODULE,
        'label': ENGINE_LABEL,
    }