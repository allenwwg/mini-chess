"""回归：「库阶段也思考」必须在所有引擎上生效。

历史缺陷：该选项只写在 ``mini_chess.py``（Python 参考版）里，
``/api/settings`` 用 ``hasattr(game, 'book_think_time')`` 当闸门，
而默认引擎 evalinc 与 cy 是编译版、没有这个字段 => 选项被静默忽略、
命中开局库仍然秒走。修法是把等待放到服务端（引擎无关）。
"""
import os
import sys
import time

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


class _StubGame:
    def __init__(self, source, reported_time=0.0):
        self.last_search_stats = {
            'source': source, 'time': reported_time,
            'nodes': 0, 'depth': 0, 'nps': 0,
        }


@pytest.fixture(scope='module')
def S():
    pytest.importorskip('flask')
    import chess_server
    return chess_server


def test_is_book_source(S):
    for src in ('pro_book', 'opening_book', 'classic_book', 'endgame',
                'egtb', 'egtb:local', 'egtb:cloud'):
        assert S._is_book_source(src), src
    for src in ('search', 'search_timeout', 'none', '', None):
        assert not S._is_book_source(src), src


def test_pause_when_book_hit(S):
    game = _StubGame('pro_book')
    t0 = time.time()
    waited = S._book_think_pause(0.15, game, 0.001)
    elapsed = time.time() - t0
    assert waited == pytest.approx(0.149, abs=0.02)
    assert elapsed >= 0.14
    # UI 的「思考时间」必须显示真实等待，否则库阶段永远是 0.0s
    assert game.last_search_stats['time'] >= 0.14
    assert game.last_search_stats['source'] == 'pro_book'


def test_no_pause_without_budget_or_on_search(S):
    game = _StubGame('pro_book')
    assert S._book_think_pause(0.0, game, 0.0) == 0.0
    assert S._book_think_pause(-1, game, 0.0) == 0.0
    assert S._book_think_pause(None, game, 0.0) == 0.0

    searching = _StubGame('search')
    t0 = time.time()
    assert S._book_think_pause(0.3, searching, 0.0) == 0.0
    assert time.time() - t0 < 0.1


def test_engine_side_pause_not_doubled(S):
    """Python 参考版引擎自己已经 sleep 过 => 服务端不得再等一遍。"""
    game = _StubGame('pro_book', reported_time=0.15)
    t0 = time.time()
    assert S._book_think_pause(0.15, game, 0.151) == 0.0
    assert time.time() - t0 < 0.1


def test_budget_survives_new_game(S):
    """new_game / switch_engine 不能把该选项丢掉（存在会话里而非 game 上）。"""
    pytest.importorskip('flask')
    S._sessions.clear()
    client = S.app.test_client()
    client.get('/api/board')
    r = client.post('/api/settings', json={'book_think_time': 1.5}).get_json()
    assert r['settings']['book_think_time'] == 1.5
    r = client.post('/api/new_game').get_json()
    assert r['success']
    assert list(S._sessions.values())[0]['book_think_time'] == 1.5
