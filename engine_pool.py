"""Runtime engine pool for the HTML UI.

Engines (slow -> fast): Python reference / Cython production /
merged S2 engine (default). Legal ids, modules and their on-disk location live
in ``engine_registry`` — this module must NOT define its own list. The
engine_selector.py picks ONE engine at process start via CHESS_ENGINE; this
module loads all ChineseChess classes on demand and migrates the live game
state between them, so the UI can switch engines mid-game without losing the
board. Only UI-facing files use this module; production UCI entrypoints are
untouched.
"""
import copy
import importlib
import os
import sys

import engine_registry as ER

ROOT = os.path.dirname(os.path.abspath(__file__))

#: 兼容旧代码的历史名字：S2 系列引擎目录（现由 engine_registry 定义）
S2_DIR = ER.extra_path('evalinc')

# 规范引擎 id 与元数据一律取自 engine_registry：本模块只负责"加载 + 状态迁移"，
# 不再自己定义合法取值，避免两处口径漂移。
ENGINE_IDS = ER.ENGINE_IDS
ENGINE_META = {
    eid: {'label': spec['label'], 'module': spec['module'], 'note': spec['note']}
    for eid, spec in ER.ENGINES.items() if eid in ENGINE_IDS
}

_CACHE = {}


def _load_class(engine_id):
    if engine_id in _CACHE:
        return _CACHE[engine_id]
    # 未知 id 立刻报错，绝不静默当成别的引擎
    eid = ER.normalize(engine_id)
    name = ER.module_of(eid)
    extra_dir = ER.extra_path(eid)
    if extra_dir and extra_dir not in sys.path:
        # pyd lives in engines/s2; its PyInit name must match the file stem.
        sys.path.insert(0, extra_dir)
    try:
        mod = importlib.import_module(name)
    except Exception as exc:
        raise RuntimeError('cannot import %s (%s)' % (name, exc))
    cls = getattr(mod, 'ChineseChess', None)
    if cls is None:
        raise RuntimeError('%s has no ChineseChess' % name)
    _CACHE[eid] = cls
    return cls


def new_game(engine_id, search_depth=3, thinking_time=5.0):
    cls = _load_class(engine_id)
    game = cls()
    game.search_depth = search_depth
    game.thinking_time = thinking_time
    # 软时间早停: 支持该开关的引擎(r6 等)在 UI 里默认开启——够稳就提前返回,
    # 硬时间仍兜底, 兼顾"回得快"与"时间准确"。引擎默认 False, 仅 UI 路径覆盖。
    if hasattr(game, 'use_soft_time'):
        game.use_soft_time = True
    return game


def migrate(src, dst):
    """Copy live game state from src into dst, then rebuild derived state.

    Works across PY (plain class) and CY/M2bc (cdef class with public fields).
    recalc_zobrist() on each implementation also rebuilds its own internal mirrors
    (_cb / _mat_pst_score / occupancy), so no private field is copied by hand.
    """
    fields = (
        'board', 'current_player', 'move_history', 'last_move',
        'position_history', 'check_history', 'halfmove_history', 'halfmove_clock',
        'ai_enabled', 'search_depth', 'thinking_time', 'use_cache',
        'use_opening_book', 'use_pro_book', 'use_endgame_book', 'display_mode',
        'resigned_loser',
    )
    for name in fields:
        if hasattr(src, name):
            val = getattr(src, name)
            try:
                setattr(dst, name, copy.deepcopy(val))
            except (TypeError, AttributeError):
                setattr(dst, name, val)
    dst.stop_requested = False
    dst.last_search_stats = {'source': 'none', 'time': 0.0, 'nodes': 0, 'depth': 0, 'nps': 0}
    if hasattr(dst, 'recalc_zobrist'):
        dst.recalc_zobrist()
    return dst


def available():
    """List engines with importability status (no side effects on cached classes)."""
    out = []
    for eid in ENGINE_IDS:
        meta = ENGINE_META[eid]
        item = {'id': eid, 'label': meta['label'], 'note': meta['note']}
        try:
            _load_class(eid)
            item['available'] = True
        except Exception as exc:
            item['available'] = False
            item['error'] = str(exc)
        out.append(item)
    return out
