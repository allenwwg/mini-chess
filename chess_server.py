from flask import Flask, jsonify, request
from flask_cors import CORS
import engine_pool
import copy
import json
import os
import sys
import time

# 控制台编码兜底：与 mini_chess 保持一致，避免 ✓/✗/emoji 输出时崩溃
if hasattr(sys.stdout, 'reconfigure'):
    try:
        sys.stdout.reconfigure(errors='replace')
    except (ValueError, OSError):
        pass

app = Flask(__name__)
CORS(app)  # Enable CORS for all routes

# Global game instance + current engine id (switchable from the UI)
game = None
current_engine = 'evalinc'
# search_depth is only an upper bound; the real stop condition should be the
# thinking-time budget. Old UI default depth=3 made a 2s budget finish in 0.6s.
DEFAULT_SEARCH_DEPTH = 12
DEFAULT_THINKING_TIME = 5.0


def init_game(engine_id=None):
    """Initialize a new game (optionally with a specific engine)."""
    global game, current_engine
    if engine_id is not None:
        current_engine = engine_id
    game = engine_pool.new_game(current_engine, DEFAULT_SEARCH_DEPTH, DEFAULT_THINKING_TIME)
    return game


def engine_label():
    meta = engine_pool.ENGINE_META[current_engine]
    return meta['label']


# Initialize game on startup (CHESS_ENGINE selects one of engine_pool.ENGINE_IDS)
_start_engine = os.environ.get('CHESS_ENGINE', '').strip().lower()
if _start_engine not in engine_pool.ENGINE_IDS:
    _start_engine = 'evalinc'
init_game(_start_engine)

def _end_reason_for(chess):
    """终局原因，优先级与 winner 一致：认输 > 长将(互长将判和 / 单方超限困毙判负)
    > 将死/困毙 > 三番重复 > 自然限着。

    天天象棋口径下，单方长将超限是"禁招"（强制变招）而非判负，仅当该方无合法
    变招（困毙）才终局，故 perpetual_check 极少出现；未超限(ongoing)不判和/判负。
    老引擎无 _longcheck_state 时回退到旧的 get_long_check_loser 判定。
    """
    if not chess.game_over:
        return None
    if chess.resigned_loser is not None:
        return 'resign'
    _st_fn = getattr(chess, '_longcheck_state', None)
    st = _st_fn() if _st_fn is not None else None
    if st == 'mutual':
        return 'mutual_check'
    if st in ('red', 'black'):
        if chess.get_long_check_loser() is not None:
            return 'perpetual_check'
        return None  # 超限但有变招 → 非终局（禁招中）
    if st == 'ongoing':
        return None  # 长将进行中未超限，不判和
    if chess.is_checkmate('red') or chess.is_checkmate('black'):
        return 'checkmate'
    if chess.get_long_check_loser() is not None:
        return 'perpetual_check'
    if chess.is_draw_by_repetition(3):
        return 'repetition'
    if chess.is_draw_by_60_moves():
        return '60_moves'
    return None


def _snapshot_for(chess):
    """某一局面的只读快照（复盘用）。deepcopy 棋盘以冻结状态，避免后续落子污染历史。"""
    lm = chess.last_move
    if lm is None:
        last = None
    else:
        last = list(lm) if all(v is not None for v in lm) else None
    return {
        'board': copy.deepcopy(chess.board),
        'current_player': chess.current_player,
        'last_move': last,
        'in_check': chess.is_in_check(chess.current_player),
        'game_over': chess.game_over,
        'winner': chess.winner,
        'end_reason': _end_reason_for(chess),
    }


def board_to_json():
    """Convert board state to JSON format"""
    return {
        'board': game.board,
        'current_player': game.current_player,
        'game_over': game.game_over,
        'winner': game.winner,
        'end_reason': _end_reason_for(game),
        'last_move': game.last_move,
        'move_history': game.move_history,
        'in_check': game.is_in_check(game.current_player),
        'search_stats': game.last_search_stats,
        'engine': engine_label(),
        'engine_id': current_engine
    }

@app.route('/')
def index():
    """直接托管前端页面，访问 http://localhost:5000 即可打开"""
    import os
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'index.html')
    with open(path, 'r', encoding='utf-8') as f:
        return f.read()


@app.route('/api/board', methods=['GET'])
def get_board():
    """Get current board state"""
    return jsonify(board_to_json())

@app.route('/api/engines', methods=['GET'])
def list_engines():
    """List available engines for the UI switcher."""
    return jsonify({'engines': engine_pool.available(), 'current': current_engine})


@app.route('/api/switch_engine', methods=['POST'])
def switch_engine():
    """Switch engine while keeping the current board position."""
    global game, current_engine
    data = request.json or {}
    engine_id = data.get('engine_id')
    if engine_id not in engine_pool.ENGINE_IDS:
        return jsonify({'success': False, 'error': 'unknown engine_id'}), 400
    if engine_id == current_engine:
        return jsonify({'success': True, 'message': 'already active', **board_to_json()})
    try:
        new_game_obj = engine_pool.new_game(engine_id, game.search_depth, game.thinking_time)
        engine_pool.migrate(game, new_game_obj)
    except Exception as exc:
        return jsonify({'success': False, 'error': 'engine switch failed: %s' % exc}), 500
    game = new_game_obj
    current_engine = engine_id
    return jsonify({'success': True, 'message': 'switched to %s' % engine_label(),
                    **board_to_json()})


@app.route('/api/new_game', methods=['POST'])
def new_game():
    """Start a new game (preserve current engine + AI settings)."""
    global game
    old = game
    new_obj = engine_pool.new_game(current_engine, DEFAULT_SEARCH_DEPTH, DEFAULT_THINKING_TIME)
    # carry over search/user settings so a new game does not reset the UI
    for name in ('search_depth', 'thinking_time', 'ai_enabled',
                 'use_opening_book', 'use_pro_book', 'use_endgame_book', 'display_mode'):
        if hasattr(old, name) and hasattr(new_obj, name):
            try:
                setattr(new_obj, name, getattr(old, name))
            except (TypeError, AttributeError):
                pass
    game = new_obj
    return jsonify({
        'success': True,
        'message': 'New game started',
        **board_to_json()
    })

@app.route('/api/legal_moves', methods=['POST'])
def get_legal_moves():
    """Get legal moves for a piece at given position"""
    data = request.json
    row = data.get('row')
    col = data.get('col')

    if row is None or col is None:
        return jsonify({'error': 'Missing row or col'}), 400

    piece = game.board[row][col]
    if piece == '.':
        return jsonify({'moves': []})

    # Check if it's the correct player's piece
    if (game.current_player == 'red' and not piece.isupper()) or \
       (game.current_player == 'black' and not piece.islower()):
        return jsonify({'moves': []})

    # Get all legal moves for this piece
    all_moves = game.get_all_legal_moves()
    piece_moves = [
        {'from': [m[0], m[1]], 'to': [m[2], m[3]]}
        for m in all_moves
        if m[0] == row and m[1] == col
    ]

    return jsonify({'moves': piece_moves})

@app.route('/api/move', methods=['POST'])
def make_move():
    """Make a move"""
    data = request.json
    start_row = data.get('start_row')
    start_col = data.get('start_col')
    end_row = data.get('end_row')
    end_col = data.get('end_col')

    if any(x is None for x in [start_row, start_col, end_row, end_col]):
        return jsonify({'error': 'Missing move coordinates'}), 400

    # Verify it's a legal move
    legal_moves = game.get_all_legal_moves()
    # 天天象棋长将"禁招"：轮到走子的超限方，会回到已见循环的续将着法须拒绝。
    # 仅当引擎实现了 _lc_filter（py/cy/r6 新口径）时生效，其余引擎回退原行为。
    _lc = getattr(game, '_lc_filter', None)
    if _lc is not None:
        legal_moves = _lc(legal_moves)
    move = (start_row, start_col, end_row, end_col)

    if move not in legal_moves:
        return jsonify({
            'success': False,
            'error': 'Illegal move',
            **board_to_json()
        }), 400

    # make_move() 已负责落子、记历史、切换玩家、设置 last_move；
    # game_over / winner 由局面实时推导，无需（也不可）在此重复设置。
    captured = game.make_move(start_row, start_col, end_row, end_col)

    return jsonify({
        'success': True,
        'captured': captured,
        **board_to_json()
    })

@app.route('/api/ai_move', methods=['POST'])
def get_ai_move():
    """Get AI move for current player"""
    if game.game_over:
        return jsonify({
            'success': False,
            'error': 'Game is over',
            **board_to_json()
        })

    # Clear previous stats so a timeout-bailout can never show stale numbers.
    game.last_search_stats = {'source': 'none', 'time': 0.0, 'nodes': 0, 'depth': 0, 'nps': 0}

    # Get AI move (time it so engines that bail on budget still expose real nps)
    print(f"AI thinking for {game.current_player}...")
    _t0 = time.time()
    best_move = game.iterative_deepening_search()
    _wall = time.time() - _t0
    # PY truth source returns early on timeout without writing last_search_stats.
    # Fill a measured-stat fallback from nodes_searched / wall so the UI can compare.
    st = getattr(game, 'last_search_stats', None) or {}
    if st.get('source', 'none') == 'none' and getattr(game, 'nodes_searched', 0) > 0:
        _nodes = int(game.nodes_searched)
        game.last_search_stats = {
            'source': 'search_timeout', 'time': round(_wall, 3),
            'nodes': _nodes, 'depth': int(game.search_depth),
            'nps': int(_nodes / _wall) if _wall > 0 else 0,
        }

    if best_move is None:
        # 无合法走法，终局状态由 game_over/winner 属性自动推导
        return jsonify({
            'success': False,
            'error': 'No legal moves',
            **board_to_json()
        })

    start_row, start_col, end_row, end_col = best_move

    # make_move() 已负责全部状态更新，禁止在此重复
    captured = game.make_move(start_row, start_col, end_row, end_col)

    return jsonify({
        'success': True,
        'move': {
            'from': [start_row, start_col],
            'to': [end_row, end_col]
        },
        'captured': captured,
        **board_to_json()
    })

@app.route('/api/settings', methods=['POST'])
def update_settings():
    """Update AI settings"""
    data = request.json

    if 'search_depth' in data:
        game.search_depth = data['search_depth']

    if 'thinking_time' in data:
        game.thinking_time = data['thinking_time']

    if 'ai_enabled' in data:
        game.ai_enabled = data['ai_enabled']

    if 'use_opening_book' in data and hasattr(game, 'use_opening_book'):
        game.use_opening_book = bool(data['use_opening_book'])

    if 'use_pro_book' in data and hasattr(game, 'use_pro_book'):
        game.use_pro_book = bool(data['use_pro_book'])

    if 'use_endgame_book' in data and hasattr(game, 'use_endgame_book'):
        game.use_endgame_book = bool(data['use_endgame_book'])

    settings = {
        'search_depth': game.search_depth,
        'thinking_time': game.thinking_time,
        'ai_enabled': game.ai_enabled,
    }
    if hasattr(game, 'use_opening_book'):
        settings['use_opening_book'] = game.use_opening_book
    if hasattr(game, 'use_pro_book'):
        settings['use_pro_book'] = game.use_pro_book
    if hasattr(game, 'use_endgame_book'):
        settings['use_endgame_book'] = game.use_endgame_book

    return jsonify({'success': True, 'settings': settings})

@app.route('/api/takeback', methods=['POST'])
def takeback():
    """悔棋：撤销最近 count 步（默认 1）。每步 undo 一个半回合(ply)。

    undo_move 内部会自己回退 board / current_player / last_move 及全部历史与
    派生状态（zobrist / 增量评估 / check_history 等），三个引擎行为一致。
    """
    data = request.json or {}
    try:
        count = int(data.get('count', 1))
    except (TypeError, ValueError):
        count = 1
    count = max(0, min(count, len(game.move_history)))
    if count <= 0:
        return jsonify({'success': False, 'error': 'No moves to undo',
                        **board_to_json()}), 400
    undone = 0
    for _ in range(count):
        last = game.move_history[-1]
        game.undo_move(last[0], last[1], last[2], last[3], last[4])
        undone += 1
    return jsonify({'success': True, 'undone': undone, **board_to_json()})


@app.route('/api/resign', methods=['POST'])
def resign():
    """认输：player（'red'/'black'）认输，对方判胜。"""
    data = request.json or {}
    player = data.get('player')
    if player not in ('red', 'black'):
        return jsonify({'success': False, 'error': 'invalid player'}), 400
    game.resign(player)
    return jsonify({'success': True, **board_to_json()})


@app.route('/api/history', methods=['GET'])
def get_history():
    """复盘：重放整局，返回每个局面（index 0 = 初始）的只读快照 + 走法列表。

    用当前引擎新建一个临时实例重放 move_history，不触碰对局中的真实 game 对象，
    因此复盘查看完全不影响进行中的对局。
    """
    fresh = engine_pool.new_game(current_engine, game.search_depth, game.thinking_time)
    snapshots = [_snapshot_for(fresh)]
    for m in game.move_history:
        fresh.make_move(m[0], m[1], m[2], m[3])
        snapshots.append(_snapshot_for(fresh))
    return jsonify({
        'success': True,
        'move_count': len(game.move_history),
        'moves': [list(m) for m in game.move_history],
        'snapshots': snapshots,
    })


if __name__ == '__main__':
    print("Starting Chinese Chess Server...")
    print("Server running at http://localhost:5000")
    app.run(debug=True, host='0.0.0.0', port=5000)
