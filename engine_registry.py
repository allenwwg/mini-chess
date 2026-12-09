#!/usr/bin/env python3
"""``CHESS_ENGINE`` 的单一真源（single source of truth）。

历史上引擎取值有两套互不兼容的口径，导致启动脚本"看着生效、其实没生效"：

================  ============================  ==============================
来源               取值                          消费方
================  ============================  ==============================
``engine_pool``   ``py`` / ``cy`` / ``evalinc`` ``chess_server.py``（UI 会话）
``engine_selector`` ``cpython``/``pypy``/``cython``/``auto``  ``uci_interface`` / ``play_*``
================  ============================  ==============================

``start_server_cpython.bat`` 设 ``CHESS_ENGINE=cpython``，而 ``chess_server.py``
按上面第一套校验，认不出来就**静默回退**到 ``evalinc``；反过来
``start_server.bat`` 设 ``evalinc``，交给 ``engine_selector`` 会直接抛
``Invalid CHESS_ENGINE``。

本模块把两套口径合并成一张表，并规定：

* 一个引擎 id 唯一对应一个模块 + 可选的 ``sys.path`` 目录；
* 环境变量只接受 id、``ALIASES`` 里的别名，或 ``auto``；
* **识别不了就抛 ``UnknownEngineError``，绝不静默回退到别的引擎**。

独立成模块（而不是塞进 engine_pool）的原因：``engine_selector`` 与
``engine_pool`` 都要用它，但二者互不依赖，塞进任一方都会引入反向依赖。
"""

import os

#: 环境变量名
ENV_VAR = 'CHESS_ENGINE'

#: ``auto`` 伪 id：只在进程入口（engine_selector）有意义，UI 菜单里不出现
AUTO = 'auto'

#: 规范引擎 id（顺序 = Web UI 引擎菜单顺序）
ENGINE_IDS = ('py', 'cy', 'evalinc')

#: 兼容写法 -> 规范 id。历史脚本/文档里的旧值继续可用，避免"换了名字就失效"。
ALIASES = {
    # 纯 Python 参考版：cpython 是 engine_selector 的旧口径
    'python': 'py',
    'pure': 'py',
    'cpython': 'py',
    # pypy 不是独立引擎，只是同一份 mini_chess.py 换运行时跑。解释器由启动脚本
    # 决定，env 里再声明一次反而造成"env 说要 PyPy、实际跑在 CPython"的错位，
    # 因此不再校验运行时（见 module 文档）。
    'pypy': 'py',
    # Cython 生产版
    'compiled': 'cy',
    'cython': 'cy',
    # S2 合并加速版（历史记录里也叫 r6 / s2）
    'r6': 'evalinc',
    's2': 'evalinc',
}

#: id -> 引擎定义。``path`` 为该引擎模块所在的额外 sys.path 目录（相对仓库根），
#: None 表示仓库根即可 import。
ENGINES = {
    'py': {
        'module': 'mini_chess',
        'label': 'Python 参考版',
        'note': '语义真源，最慢，用于对照与迁移校验',
        'path': None,
    },
    'cy': {
        'module': 'mini_chess_cy',
        'label': 'Cython 生产版',
        'note': '部署基线，中局 50–67k nps',
        'path': None,
    },
    'evalinc': {
        'module': 'mini_chess_cy_s2_r6',
        'label': 'S2 合并加速版（最快）',
        'note': '位掩码攻击图 + 纯吃子生成 + 增量评估 + 零分配走法 + 搜索层微优化 '
                '+ per-ply 走法缓冲(R1) + 搜索循环下沉 C(R2) + 状态 C 结构化(R3) '
                '+ 合法性过滤/check 测试 C 核(R4) + 搜索热路径 C 级 make/undo '
                '+ killer/history C 数组 + code 索引 Zobrist(R5) + C 级判重表(R6)',
        'path': 'engines/s2',
    },
}

#: Web UI / 服务端默认引擎（历史行为：chess_server 回退到 evalinc，此处改为显式默认）
DEFAULT_ENGINE_ID = 'evalinc'

_REPO_ROOT = os.path.dirname(os.path.abspath(__file__))


class UnknownEngineError(ValueError):
    """``CHESS_ENGINE`` 取值无法识别时抛出；禁止静默换成别的引擎。"""


def _auto_id(runtime):
    """``auto`` 的解析规则，与旧 engine_selector 保持一致。

    PyPy 上用纯 Python 版（Cython 扩展没为 PyPy 编），CPython 上用 Cython 版。
    """
    return 'py' if str(runtime or '').lower() == 'pypy' else 'cy'


def normalize(raw, allow_auto=False, runtime=None):
    """把原始字符串归一成规范引擎 id，不认识就抛 :class:`UnknownEngineError`。"""
    if raw is None:
        raise UnknownEngineError('engine id is required')
    text = str(raw).strip().lower()
    if not text:
        raise UnknownEngineError('engine id is empty')
    text = ALIASES.get(text, text)
    if text == AUTO:
        if not allow_auto:
            raise UnknownEngineError(
                'auto is only allowed for process entrypoints, not for a concrete engine')
        return _auto_id(runtime)
    if text not in ENGINES:
        raise UnknownEngineError(
            'unknown engine id %r; expected one of %s (aliases: %s)'
            % (raw, ', '.join(ENGINE_IDS), ', '.join(sorted(ALIASES))))
    return text


def from_env(default=None, allow_auto=False, runtime=None):
    """读 :data:`ENV_VAR`；未设置或为空时用 ``default``。

    ``default`` 为 ``None`` 且环境变量为空时抛错——即"没给配置"不 tolerated，
    必须显式落到某个引擎上。
    """
    raw = os.environ.get(ENV_VAR)
    if raw is None or not str(raw).strip():
        if default is None:
            raise UnknownEngineError(
                '%s is not set; set it to one of %s, or pass an explicit default'
                % (ENV_VAR, ', '.join(ENGINE_IDS)))
        raw = default
    return normalize(raw, allow_auto=allow_auto, runtime=runtime)


def spec(engine_id):
    """返回引擎定义 dict（只读用途）。"""
    return ENGINES[normalize(engine_id)]


def module_of(engine_id):
    return spec(engine_id)['module']


def extra_path(engine_id):
    """引擎模块专有目录的绝对路径；不需要额外路径时返回 ``None``。"""
    rel = spec(engine_id)['path']
    if rel is None:
        return None
    return os.path.join(_REPO_ROOT, *rel.replace('\\', '/').split('/'))


def engine_dir(engine_id=None):
    """所有引擎目录（去重、已解析为绝对路径），供构建/打包脚本遍历。"""
    if engine_id is None:
        seen, out = set(), []
        for eid in ENGINE_IDS:
            d = extra_path(eid)
            if d and d not in seen:
                seen.add(d)
                out.append(d)
        return out
    d = extra_path(engine_id)
    return [d] if d else []


def describe(valid_ids=None):
    """给错误信息/帮助文本用的一行式说明。"""
    ids = valid_ids or ENGINE_IDS
    return '%s: %s' % (ENV_VAR, ' / '.join(ids))


__all__ = [
    'ENV_VAR', 'AUTO', 'ENGINE_IDS', 'ALIASES', 'ENGINES', 'DEFAULT_ENGINE_ID',
    'UnknownEngineError', 'normalize', 'from_env', 'spec', 'module_of',
    'extra_path', 'engine_dir', 'describe',
]