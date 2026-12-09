#!/usr/bin/env python3
"""回归测试：锁定已修复的 5 类问题 + 搜索口径。运行：python test_regression.py"""
import os
import sys
import threading
import types

sys.stdout.reconfigure(errors='replace')
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from mini_chess import ChineseChess

FAILS = []


def check(name, cond, detail=''):
    print(('PASS  ' if cond else 'FAIL  ') + name + ('  ' + str(detail) if detail else ''))
    if not cond:
        FAILS.append(name)


def blank(red=(0, 3), black=(9, 5)):
    """空盘 + 两位合法九宫内的将帅（不同列，避免照面）。"""
    g = ChineseChess()
    g.board = [['.' for _ in range(9)] for _ in range(10)]
    g.board[red[0]][red[1]] = 'K'
    g.board[black[0]][black[1]] = 'k'
    g.use_opening_book = False
    g.use_cache = False
    g.thinking_time = 60.0
    return g


def test_search_convention():
    print('\n--- 搜索口径 ---')
    g = blank(); g.board[4][0] = 'R'; g.board[4][4] = 'p'; g.board[8][4] = 'r'
    g.current_player = 'red'; g.search_depth = 2
    mv = g.iterative_deepening_search_single()
    check('避开被保护的兵', mv != (4, 0, 4, 4), mv)

    g = blank(); g.board[4][0] = 'R'; g.board[4][3] = 'r'
    g.current_player = 'red'; g.search_depth = 2
    mv = g.iterative_deepening_search_single()
    check('白吃无保护的车', mv == (4, 0, 4, 3), mv)

    g = blank(); g.board[4][8] = 'r'; g.board[4][4] = 'R'
    g.current_player = 'black'; g.search_depth = 2
    mv = g.iterative_deepening_search_single()
    check('黑方白吃红车', mv == (4, 8, 4, 4), mv)


def test_server_no_double_apply():
    print('\n--- 服务端不重复落子 ---')
    flask = types.ModuleType('flask')

    class Flask:
        def __init__(self, *a, **k): pass
        def route(self, *a, **k): return lambda f: f
        def before_request(self, *a, **k): return lambda f: f
        def after_request(self, *a, **k): return lambda f: f
        def run(self, *a, **k): pass

    class Req:
        json = {}

    flask.Flask = Flask
    flask.jsonify = lambda o: o
    flask.send_from_directory = lambda *a, **k: None
    flask.g = types.SimpleNamespace()
    flask.request = Req()
    real_flask = sys.modules.get('flask')
    sys.modules['flask'] = flask
    cors = types.ModuleType('flask_cors')
    cors.CORS = lambda *a, **k: None
    sys.modules['flask_cors'] = cors
    # 其它用例（如 test_integration）可能已用真 flask 导入过 chess_server；必须先丢
    # 掉缓存重新执行，否则这里拿到的还是真 flask.g —— 脱离请求上下文会抛
    # RuntimeError。单独跑本文件时看不出差别，pytest 全量跑才会暴露。
    sys.modules.pop('chess_server', None)
    try:
        import chess_server as cs

        # 服务端已改为会话制：game/lock/engine 均挂在 flask.g 上
        flask.g.game = ChineseChess()
        flask.g.sess = {'lock': threading.Lock()}
        flask.g.engine = next(iter(cs.engine_pool.ENGINE_META))
        flask.request.json = {'start_row': 2, 'start_col': 1, 'end_row': 5, 'end_col': 1}
        r = cs.make_move()
        check('api/move 轮次只切一次', r['current_player'] == 'black', r['current_player'])
        check('api/move 历史不重复', len(r['move_history']) == 1, len(r['move_history']))

        flask.g.game.iterative_deepening_search = lambda: (5, 1, 4, 1)
        r = cs.get_ai_move()
        check('api/ai_move 轮次只切一次', r['current_player'] == 'red', r['current_player'])
        check('api/ai_move 历史不重复', len(r['move_history']) == 2, len(r['move_history']))
    finally:
        # 别把假 flask 留给后面的用例
        if real_flask is not None:
            sys.modules['flask'] = real_flask
        else:
            sys.modules.pop('flask', None)


def test_game_state():
    print('\n--- 终局状态 ---')
    g = ChineseChess()
    check('初始未终局', g.game_over is False and g.winner is None)

    g = blank(); g.board[8][0] = 'R'; g.board[9][0] = 'R'
    check('将死判定与胜方', g.game_over is True and g.winner == 'red', (g.game_over, g.winner))
    g.board[9][0] = '.'
    check('撤销后自动回退', g.game_over is False and g.winner is None)

    g = ChineseChess()
    g.handle_command('ai vs')
    check('ai vs 不越界', True)
    g.handle_command('ai nonsense')
    check('ai nonsense 有提示不崩溃', True)


def test_repetition():
    print('\n--- 重复局面判和 ---')
    g = ChineseChess()
    check('初始非重复和', g.is_draw_by_repetition() is False)

    g = blank(); g.board[4][0] = 'R'; g.current_player = 'red'
    cycle = [(4, 0, 4, 1), (9, 5, 9, 4), (4, 1, 4, 0), (9, 4, 9, 5)]
    for mv in cycle:
        g.make_move(*mv)
    check('两轮后仍未判和', g.is_draw_by_repetition() is False)
    for mv in cycle:
        g.make_move(*mv)
    check('局面重复三次判和', g.is_draw_by_repetition() is True)
    # P0: 重复和已接入终局状态与胜方
    check('重复和纳入 game_over', g.game_over is True)
    check('重复和 winner=draw', g.winner == 'draw', g.winner)


def test_60_move_rule():
    print('\n--- 自然限着 ---')
    g = blank(); g.current_player = 'red'
    check('初始限着未触发', g.is_draw_by_60_moves() is False and g.halfmove_clock == 0)
    g.natural_limit_plies = 8
    # 车 (4,0)<->(4,1) 来回，黑将 (9,5)<->(9,4) 来回，均无吃子，每个半回合 +1；共 8 步
    for k in range(2):
        g.make_move(4, 0, 4, 1); g.make_move(9, 5, 9, 4)   # +2
        g.make_move(4, 1, 4, 0); g.make_move(9, 4, 9, 5)   # +2
    check('无吃子累加到上限判和', g.halfmove_clock == 8 and g.is_draw_by_60_moves() is True
          and g.game_over is True,
          (g.halfmove_clock, g.is_draw_by_60_moves()))
    # 撤销最后一步后回退
    g.undo_move(9, 4, 9, 5, '.')
    check('撤销后限着回退且终局解除', g.halfmove_clock == 7
          and g.is_draw_by_60_moves() is False and g.game_over is False,
          g.halfmove_clock)
    # 吃子重置计数
    g2 = blank(); g2.board[4][4] = 'p'; g2.current_player = 'red'
    g2.make_move(4, 0, 4, 4)
    check('吃子重置限着计数', g2.halfmove_clock == 0, g2.halfmove_clock)
    # 兵移动重置计数
    g3 = blank(); g3.current_player = 'red'
    g3.board[3][0] = 'P'
    g3.make_move(3, 0, 4, 0)
    check('兵移动重置限着计数', g3.halfmove_clock == 0, g3.halfmove_clock)


def test_long_check():
    print('\n--- 长将（天天象棋口径：单方=禁招/超限困毙判负，互=判和，未超限=继续）---')

    def real_perp(cycles):
        """真实长将：红车(0,3)沿黑将所在列照将，黑将在(9,4)/(9,3)间挪动。
        make_move 自然记录将军=True（红车每步照将、黑将应将不照将）。"""
        g = ChineseChess()
        g.board = [['.' for _ in range(9)] for _ in range(10)]
        g.board[0][0] = 'K'
        g.board[0][3] = 'R'
        g.board[9][4] = 'k'
        g.use_opening_book = False
        g.use_cache = False
        g.thinking_time = 60.0
        g.recalc_zobrist()
        cycle = [(0, 3, 0, 4), (9, 4, 9, 3), (0, 4, 0, 3), (9, 3, 9, 4)]
        for _ in range(cycles):
            for mv in cycle:
                g.make_move(*mv)
        return g

    # 0) 集成：真实走子时 check_history 正确记录“将军”
    g0 = real_perp(1)
    check('真实走子记录将军=True/False',
          g0.check_history == [('red', True), ('black', False),
                               ('red', True), ('black', False)], g0.check_history)

    # 1) 单方长将、将军次数未超上限（2 循环=红 4 次，1 子 limit=6）
    #    → ongoing：不判负、不判和（即使重复已 3 次，也抑制重复判和）
    g = real_perp(2)
    check('未超限 state=ongoing', g._longcheck_state() == 'ongoing', g._longcheck_state())
    check('未超限 winner=None', g.winner is None, g.winner)
    check('未超限 game_over=False', g.game_over is False, g.game_over)
    check('未超限虽三次重复仍不判和', g.is_draw_by_repetition() is True
          and g.winner is None)
    full = [tuple(m) for m in g.get_all_legal_moves()]
    filt = [tuple(m) for m in g._lc_filter(g.get_all_legal_moves())]
    check('未超限 禁招 no-op（不滤子）', filt == full, (len(full), len(filt)))

    # 2) 单方长将、超限（10 循环=红 20 次 > 6）且有变招 → 禁招：
    #    不判负，且会回到已见循环的续将着法被过滤，仍有可走（变招）着法
    g = real_perp(10)
    check('超限 state=red', g._longcheck_state() == 'red', g._longcheck_state())
    check('超限可变招 winner=None', g.winner is None, g.winner)
    check('超限可变招 game_over=False', g.game_over is False, g.game_over)
    full = [tuple(m) for m in g.get_all_legal_moves()]
    filt = [tuple(m) for m in g._lc_filter(g.get_all_legal_moves())]
    removed = sorted(set(full) - set(filt))
    check('超限 续将着法被过滤', removed == [(0, 3, 0, 4)], removed)
    check('超限 过滤后仍有变招', len(filt) >= 1 and len(filt) < len(full),
          (len(full), len(filt)))
    check('兼容接口 get_long_check_loser 有变招时=None',
          g.get_long_check_loser() is None, g.get_long_check_loser())

    # 3) 互长将（双方都步步将军）→ 判和，不判某方负
    g = real_perp(3)
    g.check_history = [('red', True), ('black', True)] * 6
    check('互长将 state=mutual', g._longcheck_state() == 'mutual', g._longcheck_state())
    check('互长将 winner=draw', g.winner == 'draw', g.winner)
    check('互长将 game_over=True', g.game_over is True)
    check('互长将 get_long_check_loser=None', g.get_long_check_loser() is None)

    # 4) 无将军的普通重复 → 非长将（走重复判和通道）
    g = blank(); g.board[4][0] = 'R'
    cycle = [(4, 0, 4, 1), (9, 5, 9, 4), (4, 1, 4, 0), (9, 4, 9, 5)]
    for _ in range(2):
        for mv in cycle:
            g.make_move(*mv)
    check('无将军重复 state=None', g._longcheck_state() is None, g._longcheck_state())
    check('无将军重复 winner=draw', g.winner == 'draw', g.winner)

    # 5) 搜索层占位 None 不得误判为将军
    g = real_perp(2)
    g.check_history = [('red', None), ('black', None)] * 4
    check('占位 None 不误判长将', g._longcheck_state() is None, g._longcheck_state())


def test_delta_pruning():
    print('\n--- Delta pruning ---')
    g = blank(); g.board[4][0] = 'R'; g.board[4][4] = 'p'; g.board[8][4] = 'r'
    g.current_player = 'red'; g.search_depth = 3
    g.use_delta_pruning = True
    mv_on = g.iterative_deepening_search_single()
    g2 = blank(); g2.board[4][0] = 'R'; g2.board[4][4] = 'p'; g2.board[8][4] = 'r'
    g2.current_player = 'red'; g2.search_depth = 3
    g2.use_delta_pruning = False
    mv_off = g2.iterative_deepening_search_single()
    check('delta pruning 开关不改变战术选择', mv_on == mv_off and mv_on != (4, 0, 4, 4),
          'on=%s off=%s' % (mv_on, mv_off))


def test_search_quality():
    print('\n--- 搜索质量（优化回归） ---')
    # NMP 符号 bug：开启/关闭 null move 应走出同样的棋，不能出现 inf 评分
    g = blank(); g.board[4][0] = 'R'; g.board[4][4] = 'p'; g.board[8][4] = 'r'
    g.current_player = 'red'; g.search_depth = 3
    mv_on = g.iterative_deepening_search_single()

    g2 = blank(); g2.board[4][0] = 'R'; g2.board[4][4] = 'p'; g2.board[8][4] = 'r'
    g2.current_player = 'red'; g2.search_depth = 3
    orig = g2.alpha_beta_search
    def no_nmp(depth, alpha, beta, mx, st, ply=0, allow_null_move=True, extensions=0):
        return orig(depth, alpha, beta, mx, st, ply, False, extensions)
    g2.alpha_beta_search = no_nmp
    mv_off = g2.iterative_deepening_search_single()
    check('NMP 开关不改变选择（无 inf/毒饵）', mv_on == mv_off and mv_on != (4,0,4,4),
          'on=%s off=%s' % (mv_on, mv_off))

    # 攻击地图：不能因将帅照面把同列的士误判为受攻击
    g3 = blank(red=(0,3), black=(9,3)); g3.board[1][3] = 'A'
    ra, ba = g3._build_attack_maps()
    check('照面列上的士不被误判受攻击', (1,3) not in ba)

    # 将死检测仍然有效（evaluate_board 已移除重复判死）
    g4 = blank(red=(0,3), black=(9,5)); g4.board[8][0] = 'R'; g4.board[9][0] = 'R'
    check('将死仍被检测', g4.game_over is True and g4.winner == 'red')


if __name__ == '__main__':
    test_search_convention()
    test_server_no_double_apply()
    test_game_state()
    test_repetition()
    test_60_move_rule()
    test_long_check()
    test_delta_pruning()
    test_search_quality()
    print('\n失败项：%d' % len(FAILS))
    sys.exit(1 if FAILS else 0)
