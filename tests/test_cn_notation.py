#!/usr/bin/env python3
"""中文记谱 <-> ICCS 转换测试；用已逐手校验过的古谱 ICCS 作真值。"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

if hasattr(sys.stdout, 'reconfigure'):
    try:
        sys.stdout.reconfigure(errors='replace')
    except (ValueError, OSError):
        pass

from cn_notation import move_to_cn, cn_to_move, extract_moves, normalize_cn
from pro_opening_book import ProOpeningBook
from mini_chess import ChineseChess

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# 《自出洞来无敌手》“来”字第五局前 27 手：ICCS 与中文一一对应
ICCS = ['b2e2', 'b7e7', 'b0c2', 'b9c7', 'a0a1', 'h7f7', 'a1f1', 'd9e8',
        'e2e1', 'h9g7', 'h2e2', 'i9h9', 'h0g2', 'h9h3', 'e3e4', 'h3g3',
        'g2e3', 'a9b9', 'e4e5', 'e6e5', 'e2e5', 'e9d9', 'i0i2', 'e7e3',
        'c2e3', 'g3e3', 'i2d2']
CN = ['炮八平五', '炮2平5', '马八进七', '马2进3', '车九进一', '炮8平6',
      '车九平四', '士4进5', '炮五退一', '马8进7', '炮二平五', '车9平8',
      '马二进三', '车8进6', '兵五进一', '车8平7', '马三进五', '车1平2',
      '兵五进一', '卒5进1', '前炮进三', '将5平4', '车一进二', '炮5进4',
      '马七进五', '车7平5', '车一平六']


def run(name, fn):
    try:
        fn()
        print(f'[PASS] {name}')
        return True
    except Exception as exc:
        print(f'[FAIL] {name}: {exc}')
        import traceback
        traceback.print_exc()
        return False


def test_forward():
    g = ChineseChess()
    for uci, cn in zip(ICCS, CN):
        mv = ProOpeningBook.uci_to_engine(uci)
        got = move_to_cn(g.board, mv)
        assert got == cn, f'{uci}: 期望 {cn}, 得到 {got}'
        g.make_move(*mv, track_check=False)
    print(f'  {len(ICCS)} 手全部正向一致')


def test_backward():
    g = ChineseChess()
    for uci, cn in zip(ICCS, CN):
        legal = g.get_all_legal_moves()
        mv = cn_to_move(g.board, cn, legal)
        assert mv is not None, f'{cn}: 未匹配到合法着法'
        assert ProOpeningBook.engine_to_uci(mv) == uci, (cn, mv, uci)
        g.make_move(*mv, track_check=False)
    print(f'  {len(CN)} 手全部反查一致')


def test_fullwidth_normalize():
    assert normalize_cn(' 炮２平５* ') == '炮2平5'
    assert normalize_cn('马８进７') == '马8进7'


def test_extract():
    text = ('1. 炮八平五 炮2平5\n'
            '2. 马八进七 马２进３  有如开门迎盗。\n'
            '3. 车九进一 炮8平6\n')
    moves = extract_moves(text)
    assert moves[:6] == ['炮八平五', '炮2平5', '马八进七', '马2进3',
                         '车九进一', '炮8平6'], moves


def test_known_manual_line():
    """另一局独立交叉验证：列手炮开局。"""
    g = ChineseChess()
    seq = [('炮八平五', 'b2e2'), ('马2进3', 'b9c7'), ('马八进七', 'b0c2'),
           ('车1平2', 'a9b9'), ('车九平八', 'a0b0'), ('卒3进1', 'c6c5'),
           ('车八进六', 'b0b6')]
    for cn, uci in seq:
        mv = cn_to_move(g.board, cn, g.get_all_legal_moves())
        assert mv is not None and ProOpeningBook.engine_to_uci(mv) == uci, (cn, mv, uci)
        g.make_move(*mv, track_check=False)


if __name__ == '__main__':
    tests = [
        ('forward', test_forward),
        ('backward', test_backward),
        ('fullwidth normalize', test_fullwidth_normalize),
        ('extract moves', test_extract),
        ('second manual line', test_known_manual_line),
    ]
    results = [(n, run(n, fn)) for n, fn in tests]
    passed = sum(ok for _, ok in results)
    print(f'\nTotal: {passed}/{len(results)} passed')
    sys.exit(0 if passed == len(results) else 1)
