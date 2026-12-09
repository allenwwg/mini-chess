from flask import Flask, jsonify, request, send_from_directory, g
from flask_cors import CORS
import engine_pool
import engine_registry
import copy
import os
import sys
import time
import uuid
import threading

if hasattr(sys.stdout, 'reconfigure'):
    try:
        sys.stdout.reconfigure(errors='replace')
    except (ValueError, OSError):
        pass

app = Flask(__name__)
CORS(app)

DEFAULT_SEARCH_DEPTH = 12
DEFAULT_THINKING_TIME = 5.0

# 默认引擎：CHESS_ENGINE 未设置时取 engine_registry.DEFAULT_ENGINE_ID；
# 设置了但取值不认识 -> 启动即报错，绝不静默换成别的引擎（旧行为会让脚本名
# 与实际引擎不符，例如 start_server_cpython.bat 实际跑的是 evalinc）。
DEFAULT_ENGINE_ID = engine_registry.from_env(
    default=engine_registry.DEFAULT_ENGINE_ID)

# ===== 多用户会话管理 =====
_sessions = {}
_sessions_lock = threading.Lock()
SESSION_TTL = 86400  # 24 小时


def _cleanup_sessions():
    """清理过期会话（需持有 _sessions_lock）"""
    now = time.time()
    for k in [k for k, v in _sessions.items() if now - v['created'] > SESSION_TTL]:
        del _sessions[k]


def _get_or_create_session():
    """从 cookie/header 获取会话，无则自动创建"""
    sid = request.cookies.get('chess_sid') or request.headers.get('X-Session', '')
    with _sessions_lock:
        _cleanup_sessions()
        if sid and sid in _sessions:
            _sessions[sid]['created'] = time.time()
            return sid, _sessions[sid]
        sid = sid or uuid.uuid4().hex
        game_obj = engine_pool.new_game(DEFAULT_ENGINE_ID, DEFAULT_SEARCH_DEPTH, DEFAULT_THINKING_TIME)
        sess = {
            'game': game_obj,
            'engine': DEFAULT_ENGINE_ID,
            'lock': threading.Lock(),
            'created': time.time(),
        }
        _sessions[sid] = sess
        return sid, sess


@app.before_request
def _load_session():
    if not request.path.startswith('/api/'):
        return
    if request.path.startswith('/api/book'):
        return  # 谱库查询只读 JSON，不需要引擎会话
    g.sid, g.sess = _get_or_create_session()
    g.game = g.sess['game']
    g.engine = g.sess['engine']


@app.after_request
def _set_session_cookie(response):
    sid = getattr(g, 'sid', None)
    if sid and not request.cookies.get('chess_sid'):
        response.set_cookie('chess_sid', sid, max_age=86400, httponly=True, samesite='Lax')
    return response


# ===== 辅助函数 =====
def engine_label():
    return engine_pool.ENGINE_META[g.engine]['label']


def _end_reason_for(chess):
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
        return None
    if st == 'ongoing':
        return None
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
    game = g.game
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
        'engine_id': g.engine,
    }


# ===== 静态资源 =====
@app.route('/')
def index():
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'index.html')
    with open(path, 'r', encoding='utf-8') as f:
        return f.read()


@app.route('/study')
@app.route('/study.html')  # 主页用相对链接 study.html，子路径/根路径部署都要能命中
def study_page():
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'study.html')
    with open(path, 'r', encoding='utf-8') as f:
        return f.read()


@app.route('/wasm/<path:filename>')
def wasm_static(filename):
    base = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'wasm')
    return send_from_directory(base, filename)


# ===== API =====
@app.route('/api/board', methods=['GET'])
def get_board():
    return jsonify(board_to_json())


@app.route('/api/engines', methods=['GET'])
def list_engines():
    return jsonify({'engines': engine_pool.available(), 'current': g.engine})


@app.route('/api/switch_engine', methods=['POST'])
def switch_engine():
    data = request.json or {}
    engine_id = data.get('engine_id')
    try:
        engine_id = engine_registry.normalize(engine_id)
    except engine_registry.UnknownEngineError as exc:
        return jsonify({'success': False, 'error': str(exc)}), 400
    if engine_id == g.engine:
        return jsonify({'success': True, 'message': 'already active', **board_to_json()})
    try:
        new_game_obj = engine_pool.new_game(engine_id, g.game.search_depth, g.game.thinking_time)
        engine_pool.migrate(g.game, new_game_obj)
    except Exception as exc:
        return jsonify({'success': False, 'error': 'engine switch failed: %s' % exc}), 500
    g.sess['game'] = new_game_obj
    g.sess['engine'] = engine_id
    g.game = new_game_obj
    g.engine = engine_id
    return jsonify({'success': True, 'message': 'switched to %s' % engine_label(),
                    **board_to_json()})


@app.route('/api/new_game', methods=['POST'])
def new_game():
    old = g.game
    new_obj = engine_pool.new_game(g.engine, DEFAULT_SEARCH_DEPTH, DEFAULT_THINKING_TIME)
    for name in ('search_depth', 'thinking_time', 'ai_enabled',
                 'use_opening_book', 'use_pro_book', 'use_endgame_book', 'display_mode'):
        if hasattr(old, name) and hasattr(new_obj, name):
            try:
                setattr(new_obj, name, getattr(old, name))
            except (TypeError, AttributeError):
                pass
    g.sess['game'] = new_obj
    g.game = new_obj
    return jsonify({'success': True, 'message': 'New game started', **board_to_json()})


@app.route('/api/legal_moves', methods=['POST'])
def get_legal_moves():
    data = request.json
    row = data.get('row')
    col = data.get('col')
    if row is None or col is None:
        return jsonify({'error': 'Missing row or col'}), 400
    game = g.game
    piece = game.board[row][col]
    if piece == '.':
        return jsonify({'moves': []})
    if (game.current_player == 'red' and not piece.isupper()) or \
       (game.current_player == 'black' and not piece.islower()):
        return jsonify({'moves': []})
    all_moves = game.get_all_legal_moves()
    piece_moves = [
        {'from': [m[0], m[1]], 'to': [m[2], m[3]]}
        for m in all_moves
        if m[0] == row and m[1] == col
    ]
    return jsonify({'moves': piece_moves})


@app.route('/api/move', methods=['POST'])
def make_move():
    data = request.json
    start_row = data.get('start_row')
    start_col = data.get('start_col')
    end_row = data.get('end_row')
    end_col = data.get('end_col')
    if any(x is None for x in [start_row, start_col, end_row, end_col]):
        return jsonify({'error': 'Missing move coordinates'}), 400
    game = g.game
    with g.sess['lock']:
        legal_moves = game.get_all_legal_moves()
        _lc = getattr(game, '_lc_filter', None)
        if _lc is not None:
            legal_moves = _lc(legal_moves)
        move = (start_row, start_col, end_row, end_col)
        if move not in legal_moves:
            return jsonify({'success': False, 'error': 'Illegal move', **board_to_json()}), 400
        captured = game.make_move(start_row, start_col, end_row, end_col)
    return jsonify({'success': True, 'captured': captured, **board_to_json()})


@app.route('/api/ai_move', methods=['POST'])
def get_ai_move():
    game = g.game
    if game.game_over:
        return jsonify({'success': False, 'error': 'Game is over', **board_to_json()})
    game.last_search_stats = {'source': 'none', 'time': 0.0, 'nodes': 0, 'depth': 0, 'nps': 0}
    print("AI thinking for %s..." % game.current_player)
    _t0 = time.time()
    with g.sess['lock']:
        best_move = game.iterative_deepening_search()
    _wall = time.time() - _t0
    st = getattr(game, 'last_search_stats', None) or {}
    if st.get('source', 'none') == 'none' and getattr(game, 'nodes_searched', 0) > 0:
        _nodes = int(game.nodes_searched)
        game.last_search_stats = {
            'source': 'search_timeout', 'time': round(_wall, 3),
            'nodes': _nodes, 'depth': int(game.search_depth),
            'nps': int(_nodes / _wall) if _wall > 0 else 0,
        }
    if best_move is None:
        return jsonify({'success': False, 'error': 'No legal moves', **board_to_json()})
    start_row, start_col, end_row, end_col = best_move
    with g.sess['lock']:
        captured = game.make_move(start_row, start_col, end_row, end_col)
    return jsonify({'success': True, 'move': {'from': [start_row, start_col], 'to': [end_row, end_col]},
                    'captured': captured, **board_to_json()})


@app.route('/api/settings', methods=['POST'])
def update_settings():
    data = request.json
    game = g.game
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
    settings = {'search_depth': game.search_depth, 'thinking_time': game.thinking_time,
                'ai_enabled': game.ai_enabled}
    for name in ('use_opening_book', 'use_pro_book', 'use_endgame_book'):
        if hasattr(game, name):
            settings[name] = getattr(game, name)
    return jsonify({'success': True, 'settings': settings})


@app.route('/api/takeback', methods=['POST'])
def takeback():
    data = request.json or {}
    try:
        count = int(data.get('count', 1))
    except (TypeError, ValueError):
        count = 1
    game = g.game
    with g.sess['lock']:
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
    data = request.json or {}
    player = data.get('player')
    if player not in ('red', 'black'):
        return jsonify({'success': False, 'error': 'invalid player'}), 400
    g.game.resign(player)
    return jsonify({'success': True, **board_to_json()})


@app.route('/api/history', methods=['GET'])
def get_history():
    fresh = engine_pool.new_game(g.engine, g.game.search_depth, g.game.thinking_time)
    snapshots = [_snapshot_for(fresh)]
    for m in g.game.move_history:
        fresh.make_move(m[0], m[1], m[2], m[3])
        snapshots.append(_snapshot_for(fresh))
    return jsonify({'success': True, 'move_count': len(g.game.move_history),
                    'moves': [list(m) for m in g.game.move_history], 'snapshots': snapshots})


# ===== 谱子学习页 (study.html) 数据接口 =====
import json as _json
import random as _random

_BOOK_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                          'data', 'classic_book.json')
_BOOK_CACHE = {'data': None, 'mtime': 0.0}
_BOOK_LOCK = threading.Lock()

# 引擎初始局面（row 0 = 红方底线，row 9 = 黑方底线），90 字符 row-major
_INITIAL_FLAT = ('RHBAKABHR' + '.........' + '.C.....C.' + 'P.P.P.P.P'
                 + '.........' + '.........' + 'p.p.p.p.p' + '.c.....c.'
                 + '.........' + 'rhbakabhr')


def _book_lines():
    """懒加载 classic_book.json（mtime 变化则重载）。"""
    try:
        mtime = os.path.getmtime(_BOOK_PATH)
    except OSError:
        return []
    with _BOOK_LOCK:
        if _BOOK_CACHE['data'] is None or _BOOK_CACHE['mtime'] != mtime:
            try:
                with open(_BOOK_PATH, 'r', encoding='utf-8') as f:
                    _BOOK_CACHE['data'] = _json.load(f)
                _BOOK_CACHE['mtime'] = mtime
            except Exception:
                return []
        data = _BOOK_CACHE['data']
        return data.get('lines', []) if isinstance(data, dict) else []


def _line_brief(line, idx):
    tags = line.get('tags') or {}
    first = tags.get('first', 'red')
    return {
        'index': idx,
        'id': line.get('id'),
        'source': line.get('source', ''),
        'name': line.get('name', ''),
        'plies': len(line.get('moves', [])),
        'result': line.get('result', ''),
        'type': tags.get('type', ''),
        'event': tags.get('event', ''),
        'first': first if first in ('red', 'black') else 'red',
    }


# 谱路目录：经典古谱（全局谱）/ 象棋道古谱（按书名）/ 大师实战对局
_CLASSIC_SOURCES = ('自出洞来无敌手', '梅花谱')
_MASTER_SOURCES = ('CCPD大师对局', '东萍大师对局')
_GUPU_SOURCES = ('象棋道古谱', '东萍古谱')  # 同源 DhtmlXQ 古谱


def _line_in_group(line, group):
    if not group or group == 'all':
        return True
    src = line.get('source', '')
    tags = line.get('tags') or {}
    if group == 'classic':
        return src in _CLASSIC_SOURCES
    if group == 'xqdao':
        return src in _GUPU_SOURCES
    if group == 'source:东萍古谱':
        return src == '东萍古谱'
    if group == 'master':
        return src in _MASTER_SOURCES
    if group.startswith('event:'):
        return tags.get('event', '') == group[6:]
    if group.startswith('source:'):
        return src == group[7:]
    return True


def _line_match(line, source, ltype, q, group=''):
    if not _line_in_group(line, group):
        return False
    if source and line.get('source', '') != source:
        return False
    if ltype and (line.get('tags') or {}).get('type', '') != ltype:
        return False
    if q:
        hay = ((line.get('name', '') or '') + ' '
               + (line.get('source', '') or '') + ' '
               + ((line.get('tags') or {}).get('event', '') or '')).lower()
        if q not in hay:
            return False
    return True


@app.route('/api/book/categories', methods=['GET'])
def book_categories():
    """目录树：经典古谱 / 象棋道古谱（按书名）/ 大师对局；返回各组条数。"""
    from collections import Counter
    lines = _book_lines()
    src = Counter(l.get('source', '') for l in lines)
    ev = Counter((l.get('tags') or {}).get('event', '')
                 for l in lines if l.get('source') in _GUPU_SOURCES)
    groups = [
        {'key': 'all', 'label': '全部谱路', 'count': len(lines), 'children': []},
        {'key': 'classic', 'label': '经典古谱',
         'count': sum(src[s] for s in _CLASSIC_SOURCES),
         'children': [{'key': 'source:' + s, 'label': s, 'count': src[s]}
                      for s in _CLASSIC_SOURCES if src[s]]},
        {'key': 'xqdao', 'label': '古谱残局/排局',
         'count': sum(src[s] for s in _GUPU_SOURCES),
         'children': [{'key': 'event:' + k, 'label': k, 'count': v}
                      for k, v in sorted(ev.items(), key=lambda x: -x[1]) if k]},
        {'key': 'master', 'label': '大师实战对局',
         'count': sum(src[s] for s in _MASTER_SOURCES),
         'children': [{'key': 'source:' + s, 'label': s, 'count': src[s]}
                      for s in _MASTER_SOURCES if src[s]]},
    ]
    return jsonify({'success': True, 'groups': groups})


@app.route('/api/book/stats', methods=['GET'])
def book_stats():
    from collections import Counter
    lines = _book_lines()
    src = Counter(l.get('source', '') for l in lines)
    return jsonify({
        'success': True,
        'total': len(lines),
        'endgame': sum(1 for l in lines if l.get('start')),
        'max_plies': max((len(l.get('moves', [])) for l in lines), default=0),
        'sources': dict(src),
    })


@app.route('/api/book/lines', methods=['GET'])
def book_lines_list():
    lines = _book_lines()
    source = (request.args.get('source') or '').strip()
    ltype = (request.args.get('type') or '').strip()
    q = (request.args.get('q') or '').strip().lower()
    sort = (request.args.get('sort') or 'order').strip()
    group = (request.args.get('group') or 'all').strip()
    ltype2 = (request.args.get('ltype') or '').strip()  # 残局/全局
    if not ltype:
        ltype = ltype2
    try:
        page = max(1, int(request.args.get('page', 1)))
        per_page = min(100, max(1, int(request.args.get('per_page', 30))))
    except (TypeError, ValueError):
        page, per_page = 1, 30

    if request.args.get('random') == '1':
        pool = [i for i, l in enumerate(lines)
                if _line_match(l, source, ltype, q, group)]
        if not pool:
            return jsonify({'success': True, 'random': None})
        idx = _random.choice(pool)
        return jsonify({'success': True, 'random': _line_brief(lines[idx], idx)})

    if request.args.get('random_n'):
        # 批量随机（整本抽练用）：不重复抽 N 条
        try:
            n = min(50, max(1, int(request.args.get('random_n'))))
        except (TypeError, ValueError):
            n = 10
        pool = [i for i, l in enumerate(lines)
                if _line_match(l, source, ltype, q, group)]
        picks = _random.sample(pool, min(n, len(pool)))
        return jsonify({'success': True,
                        'batch': [_line_brief(lines[i], i) for i in picks]})

    hits = [(i, _line_brief(lines[i], i)) for i in range(len(lines))
            if _line_match(lines[i], source, ltype, q, group)]
    if sort == 'long':
        hits.sort(key=lambda x: -x[1]['plies'])
    elif sort == 'short':
        hits.sort(key=lambda x: x[1]['plies'])

    total = len(hits)
    start = (page - 1) * per_page
    items = [b for _, b in hits[start:start + per_page]]
    return jsonify({'success': True, 'total': total, 'page': page,
                    'per_page': per_page, 'pages': (total + per_page - 1) // per_page,
                    'items': items})


@app.route('/api/book/line', methods=['GET'])
def book_line_detail():
    lines = _book_lines()
    try:
        idx = int(request.args.get('index', 0))
    except (TypeError, ValueError):
        return jsonify({'success': False, 'error': 'bad index'}), 400
    if not (0 <= idx < len(lines)):
        return jsonify({'success': False, 'error': 'index out of range'}), 400
    line = lines[idx]
    tags = line.get('tags') or {}
    first = tags.get('first', 'red')
    if first not in ('red', 'black'):
        first = 'red'
    start_flat = line.get('start') or _INITIAL_FLAT
    board = [list(start_flat[r * 9:(r + 1) * 9]) for r in range(10)]

    from cn_notation import move_to_cn
    player = first
    steps = []
    for uci in line.get('moves', []):
        try:
            # 谱库 UCI 的「rank 数字」= 引擎 row（0 = 红方底线）
            sr = int(uci[1]); sc = ord(uci[0].lower()) - ord('a')
            er = int(uci[3]); ec = ord(uci[2].lower()) - ord('a')
        except (IndexError, ValueError):
            continue
        cn = None
        try:
            cn = move_to_cn(board, (sr, sc, er, ec))
        except Exception:
            pass
        steps.append({'uci': uci, 'cn': cn, 'side': player,
                      'from': [sr, sc], 'to': [er, ec]})
        piece = board[sr][sc]
        board[er][ec] = piece
        board[sr][sc] = '.'
        player = 'black' if player == 'red' else 'red'

    return jsonify({
        'success': True,
        'index': idx,
        'line': {
            'id': line.get('id'),
            'source': line.get('source', ''),
            'name': line.get('name', ''),
            'result': line.get('result', ''),
            'first': first,
            'type': tags.get('type', ''),
            'event': tags.get('event', ''),
            'url': tags.get('url', ''),
            'start': [list(start_flat[r * 9:(r + 1) * 9]) for r in range(10)],
            'steps': steps,
        },
    })


def _prewarm_engine():
    """后台预热：提前完成引擎模块导入 + 首个游戏对象构造。

    冷启动成本（pyd 导入 ~0.6s + 开局库解析等 ~0.15s）原本落在第一个
    /api/board 请求上，用户感知为"打开页面后棋盘迟迟不出来"。预热后
    服务就绪即可服务，首个请求直接命中缓存的类。失败只打印不致命
    （运行期首次请求仍会按需加载）。"""
    try:
        engine_pool.new_game(DEFAULT_ENGINE_ID, DEFAULT_SEARCH_DEPTH,
                             DEFAULT_THINKING_TIME)
        print("engine prewarm done: %s" % DEFAULT_ENGINE_ID)
    except Exception as exc:
        print("engine prewarm failed: %s" % exc)


if __name__ == '__main__':
    # 预热线程先于 app.run 启动；debug reloader 下父/子进程各跑一次，无害
    threading.Thread(target=_prewarm_engine, daemon=True).start()
    port = int(os.environ.get('CHESS_PORT', '5000'))
    debug = os.environ.get('CHESS_DEBUG', '1').strip().lower() in ('1', 'true', 'yes')
    print("Starting Chinese Chess Server...")
    print("Server running at http://localhost:%d" % port)
    app.run(debug=debug, host='0.0.0.0', port=port, threaded=True)
