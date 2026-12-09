#!/usr/bin/env python3
"""古谱路线库接入测试（不依赖 Flask/服务器）"""
import json
import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

if hasattr(sys.stdout, 'reconfigure'):
    try:
        sys.stdout.reconfigure(errors='replace')
    except (ValueError, OSError):
        pass

from classic_book import ClassicBook, parse_iccs, is_iccs
from pro_opening_book import ProOpeningBook
from mini_chess import ChineseChess, _get_classic_book


def run(name, fn):
    try:
        fn()
        print(f"[PASS] {name}")
        return True
    except Exception as exc:
        print(f"[FAIL] {name}: {exc}")
        import traceback
        traceback.print_exc()
        return False


def test_seed_loaded():
    b = ClassicBook()
    assert b.loaded, 'seed book not loaded'
    s = b.get_stats()
    assert s['lines'] >= 2, s
    assert s['positions'] >= 5, s
    assert s['max_ply'] >= 20, s
    assert '自出洞来无敌手' in s['sources'], s
    print(f"  lines={s['lines']} positions={s['positions']} max_ply={s['max_ply']}")


def test_coord_matches_pro_book():
    b = ClassicBook()
    for m in [(2, 1, 2, 4), (0, 1, 2, 2), (9, 7, 7, 6), (3, 2, 4, 2)]:
        assert b.engine_to_uci(m) == ProOpeningBook.engine_to_uci(m)
        assert b.uci_to_engine(b.engine_to_uci(m)) == m
    assert b.engine_to_uci((2, 1, 2, 4)) == 'b2e2'


def test_seed_lines_are_legal():
    """每条路线的每一步都必须是引擎合法着法（抽样前 100 条，
    含全部 40 条种子路线与首批大师/古谱路线）。"""
    from classic_book import INITIAL_FLAT
    b = ClassicBook()
    for line in b.lines[:100]:
        g = ChineseChess()
        start = line.get('start', INITIAL_FLAT)
        if start != INITIAL_FLAT:
            for r in range(10):
                g.board[r] = list(start[r * 9:(r + 1) * 9])
            g.recalc_zobrist()
            g.move_history = []
            g.current_player = line.get('tags', {}).get('first', 'red')
        for uci in line['moves']:
            mv = ProOpeningBook.uci_to_engine(uci)
            legal = g.get_all_legal_moves()
            assert tuple(mv) in (tuple(m[:4]) for m in legal), \
                f"{line['id']}: {uci} 不合法"
            g.make_move(*mv, track_check=False)
    print(f"  前 {min(100, len(b.lines))} 条路线全部合法")


def test_candidates_by_prefix():
    b = ClassicBook()
    start = b.get_candidates([])
    assert any(e['uci'] == 'b2e2' for e in start), start
    nxt = b.get_candidates([(2, 1, 2, 4), (9, 1, 7, 2)])
    assert any(e['uci'] == 'b0c2' for e in nxt), nxt
    print(f'  start 候选 {len(start)} 条，前 5: '
          f'{[e["uci"] for e in start[:5]]}')


def test_legal_filter():
    b = ClassicBook()
    move, info = b.pick_book_move([], legal_moves=[])
    assert move is None and info is None, (move, info)
    move, info = b.pick_book_move([])
    # 统一库后初始局面有数千条候选，只校验选中的是候选谱着之一
    cand = {e['uci'] for e in b.get_candidates([])}
    assert move is not None and b.engine_to_uci(move) in cand, info
    print('  picked:', info)


def test_parse_iccs():
    assert parse_iccs('b2e2b9c7 b0c2') == ['b2e2', 'b9c7', 'b0c2']
    assert parse_iccs('炮八平五') == []
    assert is_iccs('b2e2') and not is_iccs('b2e10') and not is_iccs('z2e2')


def test_add_line_and_save():
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, 'sub', 'book.json')
        b = ClassicBook(path=path)
        assert not b.loaded
        b.add_line('测试谱', '测试局', ['b2e2', 'b9c7'], result='红胜', weight=3)
        saved = b.save()
        assert os.path.exists(saved)
        b2 = ClassicBook(path=saved)
        assert b2.loaded and b2.lines[0]['source'] == '测试谱'
        assert b2.get_candidates([])[0]['uci'] == 'b2e2'


def test_engine_default_off():
    g = ChineseChess()
    # 0e984f7 起古谱库改进程级懒加载单例：构造时不加载，首次启用才加载。
    # 因此"默认关闭"用 use_classic_book + 搜索来源断言，而不是 classic_book 非 None。
    assert g.use_classic_book is False, '古谱库必须默认关闭'
    assert g.classic_book is None, '古谱库懒加载，首次启用前不应已加载'
    m = g.iterative_deepening_search()
    assert m in g.get_all_legal_moves()
    assert g.last_search_stats['source'] != 'classic_book', g.last_search_stats


def test_engine_on_follows_line():
    g = ChineseChess()
    # 引擎不再在构造时持有古谱库；取懒加载单例并预先挂上（引擎见到非 None
    # 就跳过自行加载），其余断言口径不变。
    b = _get_classic_book()
    assert b.loaded, 'data/classic_book.json 加载失败'
    g.classic_book = b
    b.lines = [dict(b.lines[0])]
    b.lines[0]['moves'] = ['b2e2', 'b9c7', 'b0c2']
    b._rebuild()
    g.use_classic_book = True
    g.use_pro_book = False
    g.use_opening_book = False
    for expect in ('b2e2', 'b9c7', 'b0c2'):
        m = g.iterative_deepening_search()
        assert m in g.get_all_legal_moves(), m
        assert b.engine_to_uci(m) == expect, (b.engine_to_uci(m), expect)
        assert g.last_search_stats['source'] == 'classic_book', g.last_search_stats
        g.make_move(*m, track_check=False)
    print('  followed:', g.pro_book.engine_to_uci(m) if g.pro_book else '')


def test_load_master_book():
    path = os.path.join(ROOT, 'data', 'master_book.json')
    if not os.path.exists(path):
        print('  skip: master_book.json 未生成')
        return
    g = ChineseChess()
    g.handle_command(f'book classic load {path}')
    assert g.classic_book.loaded, 'master book 加载失败'
    s = g.classic_book.get_stats()
    assert s['lines'] >= 1000, s
    assert s['max_ply'] >= 20, s
    g.handle_command('book classic on')
    g.use_pro_book = False
    g.use_opening_book = False
    m = g.iterative_deepening_search()
    assert m in g.get_all_legal_moves(), m
    assert g.last_search_stats['source'] == 'classic_book', g.last_search_stats
    print(f"  master: {s['lines']} 条 / {s['positions']} 局面 / 最深 {s['max_ply']} 手")


def test_book_classic_commands():
    g = ChineseChess()
    for cmd in ('book classic', 'book classic stats', 'book classic show',
                'book classic list', 'book classic on', 'book classic off',
                'book classic bogus'):
        g.handle_command(cmd)
    assert g.use_classic_book is False


if __name__ == '__main__':
    tests = [
        ('seed loaded', test_seed_loaded),
        ('coord matches pro book', test_coord_matches_pro_book),
        ('seed lines legal', test_seed_lines_are_legal),
        ('candidates by prefix', test_candidates_by_prefix),
        ('legal filter', test_legal_filter),
        ('parse iccs', test_parse_iccs),
        ('add line and save', test_add_line_and_save),
        ('engine default off', test_engine_default_off),
        ('engine on follows line', test_engine_on_follows_line),
        ('load master book', test_load_master_book),
        ('book classic commands', test_book_classic_commands),
    ]
    results = [(n, run(n, fn)) for n, fn in tests]
    passed = sum(ok for _, ok in results)
    print(f"\nTotal: {passed}/{len(results)} passed")
    sys.exit(0 if passed == len(results) else 1)
