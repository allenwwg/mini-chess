"""Runtime engine pool for the HTML UI.

Engines (slow -> fast): Python reference / Cython production /
merged S2 engine (default). Historical S2 checkpoints remain in exp_bb/s2
as provenance but are no longer exposed in the UI. The engine_selector.py picks ONE engine at
process start via CHESS_ENGINE; this module loads all ChineseChess classes on
demand and migrates the live game state between them, so the UI can switch
engines mid-game without losing the board. Only UI-facing files use this module;
production UCI entrypoints are untouched.
"""
import copy
import importlib
import os
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
S2_DIR = os.path.join(ROOT, 'exp_bb', 's2')

ENGINE_IDS = ('py', 'cy', 'evalinc')
ENGINE_META = {
    'py': {
        'label': 'Python 参考版',
        'module': 'mini_chess',
        'note': '语义真源，最慢，用于对照与迁移校验',
    },
    'cy': {
        'label': 'Cython 生产版',
        'module': 'mini_chess_cy',
        'note': '部署基线，中局 50–67k nps',
    },
    'evalinc': {
        'label': 'S2 合并加速版（最快）',
        'module': 'mini_chess_cy_s2_r6',
        'note': '位掩码攻击图 + 纯吃子生成 + 增量评估 + 零分配走法 + 搜索层微优化 + per-ply 走法缓冲(R1) + 搜索循环下沉 C(R2) + 状态 C 结构化(R3) + 合法性过滤/check 测试 C 核(R4) + 搜索热路径 C 级 make/undo + killer/history C 数组 + code 索引 Zobrist(R5) + C 级判重表(R6)，vs r5 直接同体 A/B 再提速 ~6-11%（P00 median 1.059x，P00 ~770-806k nps）',
    },
}

_CACHE = {}


def _load_class(engine_id):
    if engine_id in _CACHE:
        return _CACHE[engine_id]
    if engine_id not in ENGINE_META:
        raise ValueError('unknown engine_id: %r' % (engine_id,))
    meta = ENGINE_META[engine_id]
    name = meta['module']
    if engine_id == 'evalinc':
        # pyd lives in exp_bb/s2; its PyInit name must match the file stem.
        if S2_DIR not in sys.path:
            sys.path.insert(0, S2_DIR)
    try:
        mod = importlib.import_module(name)
    except Exception as exc:
        raise RuntimeError('cannot import %s (%s)' % (name, exc))
    cls = getattr(mod, 'ChineseChess', None)
    if cls is None:
        raise RuntimeError('%s has no ChineseChess' % name)
    _CACHE[engine_id] = cls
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
