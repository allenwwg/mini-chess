"""Unified engine selector for production entrypoints.

CHESS_ENGINE:
  cpython : CPython + mini_chess.py
  pypy    : PyPy + mini_chess.py
  cython  : CPython 3.12 + mini_chess_cy.pyd
  auto    : pypy on PyPy, cython on CPython (default)

Aliases: py/python/pure -> cpython, cy/compiled -> cython.
"""
import os
import sys

VALID_MODES = ('cpython', 'pypy', 'cython', 'auto')
ALIASES = {
    'py': 'cpython',
    'python': 'cpython',
    'pure': 'cpython',
    'cy': 'cython',
    'compiled': 'cython',
}


def _requested_mode():
    raw = os.environ.get('CHESS_ENGINE', 'auto').strip().lower()
    raw = ALIASES.get(raw, raw)
    if raw not in VALID_MODES:
        raise RuntimeError(
            'Invalid CHESS_ENGINE=%r; expected one of %s'
            % (raw, ', '.join(VALID_MODES))
        )
    return raw


def _runtime_name():
    return sys.implementation.name.lower()


_REQUESTED = _requested_mode()
RUNTIME = _runtime_name()

if _REQUESTED == 'auto':
    if RUNTIME == 'pypy':
        MODE = 'pypy'
    elif RUNTIME == 'cpython':
        MODE = 'cython'
    else:
        MODE = 'cpython'
else:
    MODE = _REQUESTED

if MODE == 'cpython':
    if RUNTIME != 'cpython':
        raise RuntimeError('CHESS_ENGINE=cpython requires CPython, got %s' % RUNTIME)
    import mini_chess as _engine
elif MODE == 'pypy':
    if RUNTIME != 'pypy':
        raise RuntimeError('CHESS_ENGINE=pypy requires PyPy, got %s' % RUNTIME)
    import mini_chess as _engine
else:
    if RUNTIME != 'cpython':
        raise RuntimeError('CHESS_ENGINE=cython requires CPython, got %s' % RUNTIME)
    try:
        import mini_chess_cy as _engine
    except Exception as exc:  # pragma: no cover - environment-dependent
        raise RuntimeError(
            'CHESS_ENGINE=cython requires importable mini_chess_cy (%s)' % exc
        ) from exc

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
