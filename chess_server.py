from flask import Flask, jsonify, request, send_from_directory, g
from flask_cors import CORS
import asyncio
import cn_notation
import chess_colloquial
import commentary
import engine_pool
import engine_registry
import copy
import hashlib
import io
import os
import re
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
            # 「库阶段也思考」的秒数（0=秒走）。存在会话里而不是引擎对象上：
            # 只有 Python 参考版实现了这个开关，编译版(cy/evalinc) 没有该字段，
            # 旧代码的 hasattr(game, ...) 判断会让选项被静默忽略。
            'book_think_time': 0.0,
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


#: 走子来源属于"库"的标记。命中这些来源时引擎是瞬间返回的（不搜索）。
_BOOK_SOURCES = frozenset(('classic_book', 'pro_book', 'opening_book', 'endgame'))


def _is_book_source(source):
    """source 是否为库命中（etb 系列形如 'egtb:local' / 'egtb:cloud'）。"""
    src = str(source or '')
    return src in _BOOK_SOURCES or src.startswith('egtb')


def _book_think_pause(budget, game, elapsed):
    """库命中后按 UI 的「库阶段也思考」补足等待，返回额外等待秒数。

    放在服务端而不是引擎里：只有 ``mini_chess.py``（Python 参考版）有
    ``_book_pause`` 与 ``book_think_time`` 字段，cy/evalinc 是编译版，
    改 .pyx 要重编 5 个模块且极易漏。统一在服务端等待对引擎一视同仁。

    引擎若已在内部等待（Python 参考版直接调 ``iterative_deepening_search``
    且自己设了 ``book_think_time``），其 ``stats['time']`` 已接近预算，
    此时不再补时，避免双重延迟。
    """
    try:
        want = max(0.0, float(budget or 0.0))
    except (TypeError, ValueError):
        want = 0.0
    if want <= 0:
        return 0.0
    stats = getattr(game, 'last_search_stats', None) or {}
    if not _is_book_source(stats.get('source')):
        return 0.0
    try:
        already = max(0.0, float(stats.get('time') or 0.0))
    except (TypeError, ValueError):
        already = 0.0
    spent = max(already, elapsed)
    remain = want - spent
    if remain <= 0:
        return 0.0
    time.sleep(remain)
    # 让 UI 的「思考时间」显示真实等待，否则库阶段永远显示 0.0s
    new_stats = dict(stats)
    new_stats['time'] = round(spent + remain, 3)
    game.last_search_stats = new_stats
    return remain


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
    # 会话层「协商和棋」：不改引擎对象（WASM/cy/py 全兼容），由用户主动提出并确认
    agreed = bool(getattr(g, 'sess', {}).get('agreed_draw'))
    return {
        'board': game.board,
        'current_player': game.current_player,
        'game_over': agreed or game.game_over,
        'winner': 'draw' if agreed else game.winner,
        'end_reason': 'agreed_draw' if agreed else _end_reason_for(game),
        'last_move': game.last_move,
        'move_history': game.move_history,
        'in_check': game.is_in_check(game.current_player),
        'search_stats': game.last_search_stats,
        'engine': engine_label(),
        'engine_id': g.engine,
    }


# ===== 静态资源 =====
def _no_cache(html):
    """页面与引擎 JS 一律 no-cache：浏览器每次回源校验（未变更仍是 304）。

    这些文件不带版本号、改完也不改名，若被浏览器按启发式规则直接复用，
    就会出现"改了 xq_worker.js / index.html 但页面行为没变"的假故障
    （库阶段思考、界面选项都是这样被误报过）。
    """
    resp = app.response_class(html, mimetype='text/html')
    resp.headers['Cache-Control'] = 'no-cache'
    return resp


@app.route('/')
def index():
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'index.html')
    with open(path, 'r', encoding='utf-8') as f:
        return _no_cache(f.read())


@app.route('/study')
@app.route('/study.html')  # 主页用相对链接 study.html，子路径/根路径部署都要能命中
def study_page():
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'study.html')
    with open(path, 'r', encoding='utf-8') as f:
        return _no_cache(f.read())


@app.route('/live')
@app.route('/live.html')   # 直播输出页（OBS 浏览器源 / 窗口捕获）
def live_page():
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'live.html')
    with open(path, 'r', encoding='utf-8') as f:
        return _no_cache(f.read())


@app.route('/vote')
@app.route('/vote.html')
def vote_page():
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'vote.html')
    with open(path, 'r', encoding='utf-8') as f:
        return _no_cache(f.read())


@app.route('/live.js')
def live_js():
    base = os.path.dirname(os.path.abspath(__file__))
    resp = send_from_directory(base, 'live.js')
    resp.headers['Cache-Control'] = 'no-cache'
    return resp


# ===== OCR ROI 可视化框选（浏览器拖拽，不依赖 tkinter）=====
_TOOLS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'tools')
_OCR_PROFILE_DEFAULT = {
    # all = 一次框住「评论+礼物+榜单」整个消息区，靠文本正则分流（一键模式默认）
    'all': {'ROOM': 'default', 'ROI': '835,198,737,713', 'CONF': '0.45', 'INTERVAL': '0.6'},
    'chat': {'ROOM': 'default', 'ROI': '390,86,360,650', 'CONF': '0.45', 'INTERVAL': '0.6'},
    'gift': {'ROOM': 'default', 'ROI': '18,86,340,310', 'CONF': '0.45', 'INTERVAL': '1.2'},
    'rank': {'ROOM': 'default', 'ROI': '18,465,340,300', 'CONF': '0.45', 'INTERVAL': '2.0'},
}
_OCR_PREVIEW = {
    'all': os.path.join(_TOOLS_DIR, 'roi_all.png'),
    'chat': os.path.join(_TOOLS_DIR, 'roi_chat.png'),
    'gift': os.path.join(_TOOLS_DIR, 'roi_gift.png'),
    'rank': os.path.join(_TOOLS_DIR, 'roi_rank.png'),
}
_OCR_ENABLE_PATH = os.path.join(_TOOLS_DIR, 'ocr_enable_config.bat')
_OCR_ALL_ROI_TXT = os.path.join(_TOOLS_DIR, 'ocr_all_roi.txt')  # 纯 ROI 一行，给 start_live.bat 读


def _read_ocr_enable():
    enabled = {'chat': True, 'gift': True, 'rank': True}
    try:
        with open(_OCR_ENABLE_PATH, encoding='utf-8') as f:
            for line in f:
                m = re.match(r'\s*set\s+"?ENABLE_(CHAT|GIFT|RANK)=([01])"?,?', line, re.I)
                if m:
                    enabled[m.group(1).lower()] = m.group(2) == '1'
    except FileNotFoundError:
        pass
    return enabled


# 三路 OCR 心跳/状态：room -> profile -> status
_ocr_status = {}
_ocr_status_lock = threading.Lock()


def _ocr_cfg_path(profile):
    profile = profile if profile in _OCR_PROFILE_DEFAULT else 'chat'
    return os.path.join(_TOOLS_DIR, 'ocr_%s_config.bat' % profile)


def _read_ocr_config(profile='chat'):
    cfg = dict(_OCR_PROFILE_DEFAULT.get(profile, _OCR_PROFILE_DEFAULT['chat']))
    prefix = profile.upper() + '_'
    try:
        with open(_ocr_cfg_path(profile), encoding='utf-8') as f:
            for line in f:
                m = re.match(r'\s*set\s+"?(?:%s)?(ROOM|ROI|CONF|INTERVAL)=([^"\r\n]*)"?' % prefix,
                             line, re.I)
                if m:
                    cfg[m.group(1).upper()] = m.group(2).strip()
    except FileNotFoundError:
        pass
    return cfg


def _write_ocr_config(profile, room, roi, conf, interval):
    p = profile.upper() + '_'
    with open(_ocr_cfg_path(profile), 'w', encoding='utf-8') as f:
        f.write('set "%sROOM=%s"\n' % (p, room))
        f.write('set "%sROI=%s"\n' % (p, roi))
        f.write('set "%sCONF=%s"\n' % (p, conf))
        f.write('set "%sINTERVAL=%s"\n' % (p, interval))


def _grab_desktop():
    from PIL import ImageGrab
    try:
        return ImageGrab.grab(all_screens=True).convert('RGB')
    except TypeError:
        return ImageGrab.grab().convert('RGB')


@app.route('/roi_frame.png')
def roi_frame_png():
    img = _grab_desktop()
    buf = io.BytesIO()
    img.save(buf, format='PNG')
    resp = app.response_class(buf.getvalue(), mimetype='image/png')
    resp.headers['Cache-Control'] = 'no-store'
    return resp


ROI_PICKER_HTML = r'''<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><title>OCR 评论区框选</title>
<style>
body{margin:0;background:#0e1428;color:#eef3ff;font-family:"Microsoft YaHei",sans-serif}
header{padding:16px 24px;border-bottom:1px solid #2c3a5e}
h1{font-size:22px;margin:0 0 6px}.tip{color:#f5c451;font-size:16px}
.bar{display:flex;gap:14px;align-items:center;margin-top:12px;flex-wrap:wrap}
input{height:34px;border-radius:8px;border:1px solid #3a4b73;background:#131c36;color:#fff;padding:0 10px}
button{height:36px;border:0;border-radius:8px;background:#f5c451;color:#241200;font-weight:700;padding:0 18px;cursor:pointer}
button:disabled{opacity:.4;cursor:default}
#wrap{padding:18px 24px}
#stage{position:relative;width:100%;max-width:100%;line-height:0;border:2px solid #3a4b73;border-radius:8px;overflow:hidden;touch-action:none;user-select:none;cursor:crosshair}
#shot{display:block;width:100%;max-width:none;height:auto;pointer-events:none;-webkit-user-drag:none}
#overlay{position:absolute;left:0;top:0;width:100%;height:100%;pointer-events:none}
#status{margin-top:12px;font-size:16px;color:#9fc0f5}
code{color:#f5c451}
</style></head><body>
<header><h1>OCR 可视化框选 · __PROFILE_NAME__</h1>
<div class="tip">当前配置：<b>__PROFILE_NAME__</b>。在下图里按住鼠标拖拽，框住对应区域；松手后点“保存配置”。</div>
<div class="bar">
<label>配置 <input id="profile" value="__PROFILE__" size="8" readonly></label>
<label>房间号 <input id="room" value="__ROOM__" size="12"></label>
<label>置信度 <input id="conf" value="__CONF__" size="6"></label>
<label>间隔秒 <input id="interval" value="__INTERVAL__" size="6"></label>
<button onclick="refresh()">重新截屏</button>
<button id="save" disabled onclick="save()">保存配置</button>
<span id="status"></span>
</div></header>
<div id="wrap"><div id="stage">
<img id="shot" src="/roi_frame.png?t=__TS__" draggable="false">
<svg id="overlay"><rect id="box" x="0" y="0" width="0" height="0" fill="rgba(245,196,81,.18)" stroke="#f5c451" stroke-width="4"/></svg>
</div></div>
<script>
const img=document.getElementById('shot'), stage=document.getElementById('stage'), svg=document.getElementById('overlay'), box=document.getElementById('box'), status=document.getElementById('status'), saveBtn=document.getElementById('save');
let start=null, roi=null;
function setViewBox(){svg.setAttribute('viewBox','0 0 '+img.naturalWidth+' '+img.naturalHeight)}
if(img.complete) setViewBox(); else img.onload=setViewBox;
function pt(e){const r=img.getBoundingClientRect();let x=(e.clientX-r.left)*img.naturalWidth/r.width,y=(e.clientY-r.top)*img.naturalHeight/r.height;x=Math.max(0,Math.min(img.naturalWidth,x));y=Math.max(0,Math.min(img.naturalHeight,y));return {x,y}}
function draw(a,b){box.setAttribute('x',Math.min(a.x,b.x));box.setAttribute('y',Math.min(a.y,b.y));box.setAttribute('width',Math.abs(a.x-b.x));box.setAttribute('height',Math.abs(a.y-b.y))}
function onMove(e){if(!start)return;e.preventDefault();const b=pt(e);draw(start,b);status.textContent='拖拽中：宽 '+Math.round(Math.abs(start.x-b.x))+' 高 '+Math.round(Math.abs(start.y-b.y))}
function onUp(e){window.removeEventListener('pointermove',onMove);if(!start)return;const a=start,b=pt(e);start=null;const x=Math.round(Math.min(a.x,b.x)),y=Math.round(Math.min(a.y,b.y)),w=Math.round(Math.abs(a.x-b.x)),h=Math.round(Math.abs(a.y-b.y));if(w<8||h<8){status.textContent='区域太小（宽'+w+' 高'+h+'），请重新拖';return}roi={x,y,w,h};draw(a,b);saveBtn.disabled=false;status.textContent='已选择：'+[x,y,w,h].join(', ')+'，点“保存配置”'}
stage.addEventListener('pointerdown',e=>{if(e.button!==undefined&&e.button!==0)return;e.preventDefault();start=pt(e);roi=null;saveBtn.disabled=true;status.textContent='拖拽中…';window.addEventListener('pointermove',onMove);window.addEventListener('pointerup',onUp,{once:true})});
img.ondragstart=()=>false;
function refresh(){const t=Date.now();img.src='/roi_frame.png?t='+t;status.textContent='已重新截屏（如未更新请刷新页面）';roi=null;saveBtn.disabled=true}
async function save(){if(!roi)return;status.textContent='保存中…';const r=await fetch('/roi_save',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({profile:document.getElementById('profile').value||'chat',room:document.getElementById('room').value||'default',conf:document.getElementById('conf').value||'0.45',interval:document.getElementById('interval').value||'0.6',...roi})});const d=await r.json();status.textContent=d.ok?('已保存 ROI='+d.roi+'，可关闭本页回到 bat 启动'):('保存失败：'+(d.error||'unknown'))}
</script></body></html>'''


@app.route('/roi_picker')
def roi_picker_page():
    profile = str(request.args.get('profile') or 'chat').lower()
    if profile not in _OCR_PROFILE_DEFAULT:
        profile = 'chat'
    cfg = _read_ocr_config(profile)
    html = (ROI_PICKER_HTML
            .replace('__PROFILE__', profile)
            .replace('__PROFILE_NAME__',
                     {'all': '整个消息区（推荐）', 'chat': '聊天消息', 'gift': '礼物消息',
                      'rank': '榜单'}.get(profile, '整个消息区（推荐）'))
            .replace('__ROOM__', cfg['ROOM'])
            .replace('__CONF__', cfg['CONF'])
            .replace('__INTERVAL__', cfg['INTERVAL'])
            .replace('__TS__', str(int(time.time()))))
    return _no_cache(html)


@app.route('/roi_save', methods=['POST'])
def roi_save():
    data = request.get_json(silent=True) or {}
    try:
        x, y, w, h = (int(data.get(k)) for k in ('x', 'y', 'w', 'h'))
    except (TypeError, ValueError):
        return jsonify({'ok': False, 'error': 'bad roi'}), 400
    if w < 8 or h < 8:
        return jsonify({'ok': False, 'error': 'roi too small'}), 400
    profile = str(data.get('profile') or 'chat').lower()
    if profile not in _OCR_PROFILE_DEFAULT:
        profile = 'chat'
    room = str(data.get('room') or 'default')[:64]
    conf = str(data.get('conf') or '0.45')[:8]
    try:
        interval = min(10.0, max(0.1, float(data.get('interval') or 0.6)))
    except (TypeError, ValueError):
        interval = 0.6
    interval_s = ('%.2f' % interval).rstrip('0').rstrip('.') or '0.6'
    roi = '%d,%d,%d,%d' % (x, y, w, h)
    _write_ocr_config(profile, room, roi, conf, interval_s)
    if profile == 'all':
        try:
            with open(_OCR_ALL_ROI_TXT, 'w', encoding='ascii') as f:
                f.write(roi + '\n')
        except OSError:
            pass
    try:
        _grab_desktop().crop((x, y, x + w, y + h)).save(_OCR_PREVIEW[profile])
    except Exception:
        pass
    return jsonify({'ok': True, 'roi': roi, 'room': room, 'conf': conf,
                    'interval': interval_s, 'profile': profile,
                    'preview': os.path.relpath(_OCR_PREVIEW[profile]).replace('\\', '/')})


@app.route('/live/ocr_heartbeat', methods=['POST'])
def live_ocr_heartbeat():
    """OCR 进程心跳：记录每路最后识别文本/时间，供状态看板判断掉线。"""
    data = request.get_json(silent=True) or {}
    room = str(data.get('room') or 'default')[:64]
    profile = str(data.get('profile') or 'chat').lower()
    if profile not in _OCR_PROFILE_DEFAULT:
        return jsonify({'ok': False, 'error': 'unknown profile'}), 400
    item = {
        'ts': time.time(),
        'roi': str(data.get('roi') or '')[:64],
        'interval': str(data.get('interval') or '')[:16],
        'conf': str(data.get('conf') or '')[:16],
        'last_text': str(data.get('last_text') or '')[:120],
        'last_kind': str(data.get('last_kind') or '')[:32],
        'count': 0,
    }
    with _ocr_status_lock:
        room_status = _ocr_status.setdefault(room, {})
        old = room_status.get(profile) or {}
        item['count'] = int(old.get('count') or 0) + 1
        room_status[profile] = item
    return jsonify({'ok': True, 'profile': profile, 'room': room, 'count': item['count']})


@app.route('/live/ocr_status')
def live_ocr_status():
    room = str(request.args.get('room') or 'default')[:64]
    now = time.time()
    with _ocr_status_lock:
        statuses = {p: dict(v) for p, v in (_ocr_status.get(room) or {}).items()}
    enabled = _read_ocr_enable()
    # all 单路模式与旧三路互斥：all 有心跳时，把未启动的三路标为禁用，
    # 避免看板把「压根没开」误报成「掉线红卡」。
    all_st = statuses.get('all') or {}
    all_ok = bool(all_st) and all_st.get('ts') and now - all_st['ts'] <= max(5.0, 4 * 0.6)
    out = []
    for profile in _OCR_PROFILE_DEFAULT:
        st = statuses.get(profile) or {}
        is_enabled = enabled.get(profile, True)
        if all_ok and profile in ('chat', 'gift', 'rank'):
            is_enabled = False
        interval = 0.6
        try:
            interval = max(0.1, float(st.get('interval') or
                                       _OCR_PROFILE_DEFAULT[profile]['INTERVAL']))
        except (TypeError, ValueError):
            pass
        age = None
        if st.get('ts'):
            age = round(now - st['ts'], 1)
        threshold = max(5.0, interval * 4)
        out.append({
            'profile': profile,
            'enabled': is_enabled,
            'ok': is_enabled and bool(st) and age is not None and age <= threshold,
            'alive': is_enabled and bool(st) and age is not None and age <= threshold,
            'age': age,
            'threshold': round(threshold, 1),
            'count': st.get('count') or 0,
            'roi': st.get('roi') or '',
            'interval': st.get('interval') or _OCR_PROFILE_DEFAULT[profile]['INTERVAL'],
            'conf': st.get('conf') or _OCR_PROFILE_DEFAULT[profile]['CONF'],
            'last_text': st.get('last_text') or '',
            'last_kind': st.get('last_kind') or '',
        })
    return jsonify({'ok': True, 'room': room, 'now': now, 'profiles': out})


OCR_STATUS_HTML = r'''<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<title>OCR 状态看板</title><style>
body{margin:0;background:#0e1428;color:#eef3ff;font-family:"Microsoft YaHei",sans-serif}
header{padding:16px 24px;border-bottom:1px solid #2c3a5e;display:flex;gap:16px;align-items:center}
h1{font-size:22px;margin:0}input{height:34px;border-radius:8px;border:1px solid #3a4b73;background:#131c36;color:#fff;padding:0 10px}
#grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(300px,1fr));gap:16px;padding:20px}
.card{background:#151f3b;border:1px solid #2c3a5e;border-radius:12px;padding:18px}
.card.ok{border-color:#5ed694}.card.bad{border-color:#ff6b60}.card.disabled{border-color:#3a4b73;opacity:.62}
.name{font-size:20px;font-weight:700;margin-bottom:8px}.ok{color:#6ee7a2}.bad{color:#ff8d80}.disabled{color:#7f92b8}
.row{margin:6px 0;font-size:15px;color:#b9c8e8}.text{color:#f5c451;word-break:break-all}
</style></head><body>
<header><h1>OCR 状态看板</h1><label>房间 <input id="room" value="default" size="12"></label><span id="clock"></span></header>
<div id="grid"></div>
<script>
const grid=document.getElementById('grid'),roomEl=document.getElementById('room'),clock=document.getElementById('clock');
async function load(){const room=roomEl.value||'default';try{const d=await fetch('/live/ocr_status?room='+encodeURIComponent(room)+'&_='+Date.now()).then(r=>r.json());clock.textContent='更新 ' + new Date().toLocaleTimeString();grid.innerHTML=(d.profiles||[]).map(p=>{const cls=!p.enabled?'disabled':(p.alive?'ok':'bad');const label=!p.enabled?'已禁用':(p.alive?'运行中':'掉线');return `<div class="card ${cls}"><div class="name">${p.profile.toUpperCase()} <span class="${cls}">${label}</span></div><div class="row">心跳：${p.age===null?'无':p.age+'s前'} / 阈值 ${p.threshold}s</div><div class="row">帧数：${p.count} · 间隔：${p.interval}s · 置信度：${p.conf}</div><div class="row">ROI：${p.roi||'未设置'}</div><div class="row">最后类型：${p.last_kind||'-'}</div><div class="row text">最后文本：${p.last_text||'-'}</div></div>`}).join('')}catch(e){grid.innerHTML='<div class="card bad">状态接口不可用</div>'}}
roomEl.addEventListener('change',load);load();setInterval(load,2000);
</script></body></html>'''


@app.route('/ocr_status')
def ocr_status_page():
    return _no_cache(OCR_STATUS_HTML)


# ===== Edge 神经网络 TTS（服务端合成 + 文件缓存）=====
_TTS_CACHE_DIR = os.path.join(_TOOLS_DIR, 'tts_cache')
_TTS_VOICES = {
    'xiaoxiao': 'zh-CN-XiaoxiaoNeural',
    'yunxi': 'zh-CN-YunxiNeural',
    'xiaoyi': 'zh-CN-XiaoyiNeural',
    'yunyang': 'zh-CN-YunyangNeural',
}
_TTS_DEFAULT_VOICE = 'xiaoxiao'
_TTS_GEN_LOCK = threading.Lock()
_TTS_STATS_LOCK = threading.Lock()
_TTS_STATS = {
    'ok': 0, 'fail': 0, 'hit': 0, 'miss': 0,
    'last_ts': 0.0, 'last_text': '', 'last_voice': '',
    'last_cache': '', 'last_error': '',
}
_TTS_FIXED_TEXTS = [
    '语音报谱已开启', '字幕已开启',
    '红方胜', '黑方胜', '和棋', '将军',
    '欢迎新观众进入直播间！发评论可投票、分组、求和、悔棋、认输',
    '我是本直播间的AI象棋解说助手，负责讲棋和互动播报。',
    '觉得精彩帮忙点个赞，关注主播不迷路，小星星也可以刷起来！',
    '喜欢这盘棋的朋友，点赞关注走一波，点亮小星星支持一下！',
    '想看更多象棋妙局，点关注、点赞，顺手刷几颗小星星！',
    '谢谢观众点赞！', '感谢观众关注主播！', '感谢观众的小星星！',
    '恭喜观众登上榜一！', '观众投票通过，悔棋一手',
    '双方协商和棋', '主播对局中，观众互动不影响棋局',
]


def _tts_clean_text(text):
    s = re.sub(r'[\x00-\x1f]+', ' ', str(text or '')).strip()
    return s[:120]


def _tts_voice_name(voice):
    v = str(voice or _TTS_DEFAULT_VOICE).lower()
    return _TTS_VOICES.get(v, _TTS_VOICES[_TTS_DEFAULT_VOICE])


def _tts_rate(rate):
    try:
        n = int(rate)
    except (TypeError, ValueError):
        n = 0
    n = max(-20, min(20, n))
    return ('+%d%%' % n) if n >= 0 else ('%d%%' % n)


def _tts_cache_path(text, voice, rate):
    key = hashlib.sha256((text + '|' + voice + '|' + rate).encode('utf-8')).hexdigest()
    return os.path.join(_TTS_CACHE_DIR, key[:20] + '.mp3')


def _tts_synth_file(text, voice, rate, path):
    import edge_tts
    temp = path + '.tmp'
    communicate = edge_tts.Communicate(text, voice, rate=rate)
    asyncio.run(communicate.save(temp))
    if not os.path.exists(temp) or os.path.getsize(temp) < 100:
        raise RuntimeError('empty tts audio')
    os.replace(temp, path)
    return path


def _tts_get_audio(text, voice_key, rate_value, allow_generate=True):
    text = _tts_clean_text(text)
    if not text:
        raise ValueError('empty text')
    voice = _tts_voice_name(voice_key)
    rate = _tts_rate(rate_value)
    os.makedirs(_TTS_CACHE_DIR, exist_ok=True)
    path = _tts_cache_path(text, voice, rate)
    if os.path.exists(path) and os.path.getsize(path) > 100:
        return path, True
    if not allow_generate:
        return None, False
    with _TTS_GEN_LOCK:
        if os.path.exists(path) and os.path.getsize(path) > 100:
            return path, True
        return _tts_synth_file(text, voice, rate, path), False


def _tts_prewarm(force=False):
    done = 0
    failed = 0
    for text in _TTS_FIXED_TEXTS:
        try:
            _, hit = _tts_get_audio(text, _TTS_DEFAULT_VOICE, 0,
                                    allow_generate=True)
            if not hit:
                done += 1
        except Exception as exc:
            failed += 1
            print('[tts] prewarm failed: %s' % exc)
    return {'done': done, 'failed': failed, 'total': len(_TTS_FIXED_TEXTS)}


@app.route('/live/tts', methods=['POST'])
def live_tts():
    """Edge 神经网络 TTS：返回 mp3；同文本+音色+语速命中文件缓存。"""
    data = request.get_json(silent=True) or {}
    text = _tts_clean_text(data.get('text'))
    if not text:
        return jsonify({'ok': False, 'error': 'empty text'}), 400
    try:
        path, hit = _tts_get_audio(text, data.get('voice'), data.get('rate', 0))
        with open(path, 'rb') as f:
            audio = f.read()
        resp = app.response_class(audio, mimetype='audio/mpeg')
        resp.headers['Cache-Control'] = 'public, max-age=86400'
        voice = _tts_voice_name(data.get('voice'))
        cache_tag = 'hit' if hit else 'miss'
        resp.headers['X-TTS-Voice'] = voice
        resp.headers['X-TTS-Cache'] = cache_tag
        with _TTS_STATS_LOCK:
            _TTS_STATS['ok'] += 1
            _TTS_STATS['hit' if hit else 'miss'] += 1
            _TTS_STATS['last_ts'] = time.time()
            _TTS_STATS['last_text'] = text[:60]
            _TTS_STATS['last_voice'] = voice
            _TTS_STATS['last_cache'] = cache_tag
            _TTS_STATS['last_error'] = ''
        return resp
    except Exception as exc:
        print('[tts] synth failed: %s' % exc)
        with _TTS_STATS_LOCK:
            _TTS_STATS['fail'] += 1
            _TTS_STATS['last_ts'] = time.time()
            _TTS_STATS['last_error'] = str(exc)[:180]
            _TTS_STATS['last_text'] = text[:60]
        return jsonify({'ok': False, 'error': 'tts_failed'}), 503


@app.route('/live/tts/prewarm', methods=['POST'])
def live_tts_prewarm():
    return jsonify({'ok': True, **_tts_prewarm()})


@app.route('/live/tts/status')
def live_tts_status():
    try:
        files = [f for f in os.listdir(_TTS_CACHE_DIR) if f.endswith('.mp3')]
    except FileNotFoundError:
        files = []
    with _TTS_STATS_LOCK:
        stats = dict(_TTS_STATS)
    return jsonify({'ok': True, 'cache_files': len(files),
                    'default_voice': _TTS_VOICES[_TTS_DEFAULT_VOICE],
                    'voices': _TTS_VOICES, **stats})


@app.route('/wasm/<path:filename>')
def wasm_static(filename):
    base = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'wasm')
    resp = send_from_directory(base, filename)
    resp.headers['Cache-Control'] = 'no-cache'
    return resp


@app.route('/coi-sw.js')
def coi_sw():
    # Must be served from /chess/ root so the Service Worker scope covers the app.
    base = os.path.dirname(os.path.abspath(__file__))
    return send_from_directory(base, 'coi-sw.js')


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
    g.sess['agreed_draw'] = False
    g.sess['master_line_idx'] = None  # 大师库选局游标随新局重置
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
        # 库命中时搜索几乎零耗时，按「库阶段也思考」补足等待。放在锁内，
        # 避免等待期间别处的 /move 让预计算的这步变成非法走法。
        _book_think_pause(g.sess.get('book_think_time', 0.0), game,
                          time.time() - _t0)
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


@app.route('/api/eval', methods=['POST'])
def api_eval():
    """只搜索不落子的快速评估（直播页「上帝视角」评估条/推荐箭头用）。

    语义与 /api/ai_move 的搜索一致，但：① 不 make_move；② 临时关闭全部
    库开关（库命中不给分，评估条需要真实搜索分）；③ 把 last_search_stats
    还原，避免污染 /api/board 面板显示的"上一步搜索"。
    score 约定为红方为正的绝对分（与 mini_chess best_value 一致）。
    """
    data = request.json or {}
    game = g.game
    if game.game_over:
        return jsonify({'success': False, 'error': 'Game is over'}), 200
    try:
        think_ms = float(data.get('think_ms') or 0)
    except (TypeError, ValueError):
        think_ms = 0.0

    book_flags = ('use_opening_book', 'use_pro_book', 'use_classic_book', 'use_endgame_book')
    saved = {k: getattr(game, k, None) for k in book_flags}
    saved_stats = getattr(game, 'last_search_stats', None)
    saved_tt = getattr(game, 'thinking_time', None)
    for k in book_flags:
        if hasattr(game, k):
            try:
                setattr(game, k, False)
            except (TypeError, AttributeError):
                pass
    if think_ms > 0 and hasattr(game, 'thinking_time'):
        try:
            game.thinking_time = max(0.2, min(10.0, think_ms / 1000.0))
        except (TypeError, AttributeError):
            pass
    best_move = None
    try:
        with g.sess['lock']:
            best_move = game.iterative_deepening_search()
            ev = dict(getattr(game, 'last_search_stats', None) or {})
    finally:
        for k, v in saved.items():
            if v is not None:
                try:
                    setattr(game, k, v)
                except (TypeError, AttributeError):
                    pass
        if saved_tt is not None:
            try:
                game.thinking_time = saved_tt
            except (TypeError, AttributeError):
                pass
        game.last_search_stats = saved_stats

    mv = list(best_move) if best_move else None
    uci = None
    if mv:
        # ICCS 串：列 a-i=col 0-8，行号=row（与 pikafish_worker 的 uciToMove 互逆）
        uci = '%s%d%s%d' % (chr(97 + mv[1]), mv[0], chr(97 + mv[3]), mv[2])
    score = ev.get('score', 0)
    try:
        score = int(score)
    except (TypeError, ValueError):
        score = 0
    return jsonify({
        'success': True,
        'score': score,
        'score_type': 'cp',
        'bestmove': mv,
        'bestmove_uci': uci,
        'stats': {
            'source': ev.get('source', 'search'),
            'time': ev.get('time', 0),
            'nodes': ev.get('nodes', 0),
            'depth': ev.get('depth', 0),
            'nps': ev.get('nps', 0),
        },
    })


@app.route('/api/settings', methods=['POST'])
def update_settings():
    data = request.json
    game = g.game
    if 'search_depth' in data:
        game.search_depth = data['search_depth']
    if 'thinking_time' in data:
        game.thinking_time = data['thinking_time']
    if 'book_think_time' in data:
        # 存会话级字段：编译版引擎没有这个属性，挂到 game 上会被 hasattr 挡住。
        try:
            _bt = max(0.0, float(data['book_think_time'] or 0))
        except (TypeError, ValueError):
            _bt = 0.0
        g.sess['book_think_time'] = _bt
        # 引擎自身支持就地思考时（Python 参考版）同步一份，供其独立使用时生效。
        if 'book_think_time' in getattr(game, '__dict__', {}):
            game.book_think_time = _bt
    if 'ai_enabled' in data:
        game.ai_enabled = data['ai_enabled']
    if 'use_opening_book' in data and hasattr(game, 'use_opening_book'):
        game.use_opening_book = bool(data['use_opening_book'])
    if 'use_pro_book' in data and hasattr(game, 'use_pro_book'):
        game.use_pro_book = bool(data['use_pro_book'])
    if 'use_endgame_book' in data and hasattr(game, 'use_endgame_book'):
        game.use_endgame_book = bool(data['use_endgame_book'])
    settings = {'search_depth': game.search_depth, 'thinking_time': game.thinking_time,
                'ai_enabled': game.ai_enabled,
                'book_think_time': g.sess.get('book_think_time', 0.0)}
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
        if 'agreed_draw' in g.sess:
            g.sess['agreed_draw'] = False   # 悔棋撤销和棋终局
    return jsonify({'success': True, 'undone': undone, **board_to_json()})


@app.route('/api/resign', methods=['POST'])
def resign():
    data = request.json or {}
    player = data.get('player')
    if player not in ('red', 'black'):
        return jsonify({'success': False, 'error': 'invalid player'}), 400
    g.game.resign(player)
    return jsonify({'success': True, **board_to_json()})


@app.route('/api/draw', methods=['POST'])
def agreed_draw():
    """协商和棋：会话层标志，双方/主播确认后立即终局；悔棋或新局可撤销。"""
    data = request.json or {}
    action = str(data.get('action') or 'offer')
    with g.sess['lock']:
        if action == 'cancel':
            g.sess['agreed_draw'] = False
        elif action == 'accept':
            g.sess['agreed_draw'] = True
        else:   # offer：仅登记意向，不直接终局
            g.sess['draw_offered_by'] = str(data.get('player') or 'red')[:5]
    return jsonify({'success': True, 'action': action, **board_to_json()})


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
# 引擎每次 new_game 会 random.seed(42)，全局 RNG 不能用于选谱（否则每局同一条）
_MASTER_RNG = _random.SystemRandom()
from classic_book import (engine_to_uci as _engine_to_uci,
                          uci_to_engine as _uci_to_engine)

_BOOK_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                          'data', 'classic_book.json')
# 扩展库（WXF 世界象棋联合会 + 东萍棋谱仓库，ICCS 导入）；存在即合并加载
_BOOK_EXTRA_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                'data', 'master_games.json')
_BOOK_FILES = (_BOOK_PATH, _BOOK_EXTRA_PATH)
_BOOK_CACHE = {'parts': {}}   # path -> (mtime, lines)
_BOOK_LOCK = threading.Lock()

# 引擎初始局面（row 0 = 红方底线，row 9 = 黑方底线），90 字符 row-major
_INITIAL_FLAT = ('RHBAKABHR' + '.........' + '.C.....C.' + 'P.P.P.P.P'
                 + '.........' + '.........' + 'p.p.p.p.p' + '.c.....c.'
                 + '.........' + 'rhbakabhr')


def _book_lines():
    """懒加载谱路库：主库 + 扩展库（各自 mtime 变化才重载对应文件）。"""
    out = []
    with _BOOK_LOCK:
        for p in _BOOK_FILES:
            try:
                mtime = os.path.getmtime(p)
            except OSError:
                continue
            ent = _BOOK_CACHE['parts'].get(p)
            if ent is None or ent[0] != mtime:
                try:
                    with open(p, 'r', encoding='utf-8') as f:
                        data = _json.load(f)
                    lines = (data.get('lines', [])
                             if isinstance(data, dict) else data)
                except Exception:
                    continue
                ent = _BOOK_CACHE['parts'][p] = (mtime, lines)
            out.extend(ent[1])
    return out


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
_MASTER_SOURCES = ('CCPD大师对局', '东萍大师对局',
                   '世界象棋联合会', '东萍棋谱仓库')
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


# ===== 直播谱库走子 =====
# 谱库按收录顺序前若干条常是同名开局，轮播时先洗牌一次，相邻局才有变化。
_BOOK_POOL_CACHE = {}

#: 直播可选的谱池：master=大师对局（全全局）；classic=古谱全局（残局有自定义
#: 起点，不能按走法历史匹配，故只收无 start 的全局谱）
_BOOK_POOL_FILTERS = {
    'master': lambda l: (l.get('source') or '') in _MASTER_SOURCES,
    'classic': lambda l: ((l.get('source') or '') in
                          (_CLASSIC_SOURCES + _GUPU_SOURCES)
                          and not l.get('start')),
}
_BOOK_POOL_KINDS = frozenset(_BOOK_POOL_FILTERS)


def _book_pool(kind):
    kind = kind if kind in _BOOK_POOL_KINDS else 'master'
    cached = _BOOK_POOL_CACHE.get(kind)
    if cached is not None:
        return cached
    pool = [l for l in _book_lines()
            if l.get('moves') and _BOOK_POOL_FILTERS[kind](l)]
    shuffled = list(pool)
    _MASTER_RNG.shuffle(shuffled)
    _BOOK_POOL_CACHE[kind] = shuffled
    return shuffled



def _move_history_ucis(game):
    """引擎着法历史 -> UCI 串列表（与谱库 moves 对齐）。"""
    out = []
    for m in (getattr(game, 'move_history', None) or []):
        try:
            out.append(_engine_to_uci(tuple(m[:4])))
        except (IndexError, TypeError, ValueError):
            break
    return out


def _master_prefix_ok(line, hist):
    """该大师对局的前 hist 手与当前棋局一致，且还有下一手可取。"""
    mv = line.get('moves') or []
    return len(mv) > len(hist) and list(mv[:len(hist)]) == hist


def _select_master_line(pool, mode, hist, sess):
    """选一条与当前历史匹配的大师对局，返回 (line, pool_index)。

    random: 每次从所有匹配谱中随机选一局；
    cycle:  按 pool 顺序轮播，一局走完（或被带偏）再进下一局。
    """
    n = len(pool)
    if not n:
        return None, None
    idx = sess.get('master_line_idx')
    # 空历史（新局第一步）：任何谱的「前 0 手」都匹配，此时绝不能复用上次
    # 的谱，否则 WASM 本地 new_game（不经过服务端 /api/new_game）会让每局
    # 都停在同一盘。必须按 mode 重新选。
    if hist and isinstance(idx, int) and 0 <= idx < n \
            and _master_prefix_ok(pool[idx], hist):
        return pool[idx], idx
    if mode == 'cycle':
        cur = sess.get('master_cursor', -1)
        for k in range(1, n + 1):
            j = (cur + k) % n
            if _master_prefix_ok(pool[j], hist):
                sess['master_cursor'] = j
                return pool[j], j
        return None, None
    cands = [j for j, l in enumerate(pool) if _master_prefix_ok(l, hist)]
    if not cands:
        return None, None
    j = _MASTER_RNG.choice(cands)
    sess['master_cursor'] = j
    return pool[j], j


@app.route('/api/master_move', methods=['POST'])
def master_move():
    """直播用：从大师对局库取下一手。

    服务端引擎模式：直接落子并返回棋盘；
    WASM 模式（body.moves 提供历史、commit=False）：只返回着法与选谱信息，
    由浏览器本地引擎落子，保证两条路径的棋盘状态一致。
    """
    game = g.game
    data = request.json or {}
    mode = str(data.get('mode') or 'random')
    if mode not in ('random', 'cycle'):
        mode = 'random'
    kind = str(data.get('pool') or 'master')
    if kind not in _BOOK_POOL_KINDS:
        kind = 'master'
    if g.sess.get('master_pool') != kind:
        # 切换谱池：旧池的索引在新池里无意义，必须重置游标
        g.sess['master_pool'] = kind
        g.sess['master_line_idx'] = None
        g.sess['master_cursor'] = -1
    incoming = data.get('moves')
    commit = data.get('commit', True) is not False
    work = game
    if isinstance(incoming, list):
        # WASM 本地引擎是局面真相：在临时引擎上重放历史后选谱
        try:
            work = engine_pool.new_game(
                g.engine, getattr(game, 'search_depth', DEFAULT_SEARCH_DEPTH),
                getattr(game, 'thinking_time', DEFAULT_THINKING_TIME))
            for m in incoming:
                work.make_move(int(m[0]), int(m[1]), int(m[2]), int(m[3]))
        except (TypeError, ValueError, IndexError):
            return jsonify({'success': False, 'error': 'Bad moves history'})
    if getattr(work, 'game_over', False):
        return jsonify({'success': False, 'error': 'Game is over',
                        **board_to_json()})
    pool = _book_pool(kind)
    _t0 = time.time()
    chosen, idx = None, -1
    with g.sess['lock']:
        hist = _move_history_ucis(work)
        legal_moves = work.get_all_legal_moves()
        _lc = getattr(work, '_lc_filter', None)
        if _lc is not None:
            legal_moves = _lc(legal_moves)
        legal = {tuple(m[:4]) for m in legal_moves}
        chosen, idx = _select_master_line(pool, mode, hist, g.sess)
        move = None
        if chosen is not None:
            uci = chosen['moves'][len(hist)]
            try:
                mv = _uci_to_engine(uci)
            except (IndexError, TypeError, ValueError):
                mv = None
            if mv is not None and tuple(mv[:4]) in legal:
                move = tuple(mv[:4])
                g.sess['master_line_idx'] = idx
                work.last_search_stats = {
                    'source': 'classic_book', 'time': 0.0, 'nodes': 0,
                    'depth': 0, 'nps': 0,
                    'info': (chosen.get('source', '') + '/' +
                             chosen.get('name', '')),
                }
                budget = g.sess.get('book_think_time', 0.0)
                if data.get('think') is not None:
                    try:
                        budget = max(0.0, float(data['think']))
                    except (TypeError, ValueError):
                        pass
                _book_think_pause(budget, work, time.time() - _t0)
        if move is None:
            # 谱走到头或被人类着法带偏：回退引擎搜索，直播不中断
            work.last_search_stats = {'source': 'none', 'time': 0.0,
                                      'nodes': 0, 'depth': 0, 'nps': 0}
            move = work.iterative_deepening_search()
        if move is None:
            return jsonify({'success': False, 'error': 'No legal moves',
                            **board_to_json()})
        sr, sc, er, ec = move[:4]
        captured = work.make_move(sr, sc, er, ec) if commit else '.'
    st = getattr(work, 'last_search_stats', None) or {}
    out = {
        'success': True,
        'move': {'from': [sr, sc], 'to': [er, ec]},
        'captured': captured,
        'book': (chosen.get('name', '') if chosen is not None
                 and st.get('source') == 'classic_book' else ''),
        'book_index': (idx if chosen is not None
                       and st.get('source') == 'classic_book' else -1),
        'search_stats': st,
    }
    if commit:
        out.update(board_to_json())
    return jsonify(out)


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

    if request.args.get('endgames_n'):
        # 残局挑战：从带自定义起点的残局/排局池里不重复抽 N 局
        try:
            n = min(50, max(1, int(request.args.get('endgames_n'))))
        except (TypeError, ValueError):
            n = 5
        pool = [i for i, l in enumerate(lines)
                if l.get('start') and (not q or q in (
                    (l.get('name', '') or '') + ' ' +
                    (l.get('source', '') or '')).lower())]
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


# ===== 直播房间（OBS 浏览器源同步）=====
# 内存态：room -> (ts, payload)。对弈端（live.html play/auto，或其它导播脚本）
# POST /live/push 推局面，输出端（live.html?mode=follow）GET /live/pull 轮询。
# 刻意不走 /api/ 前缀：WASM 模式下页面的 fetch('/api/*') 会被本地引擎 shim
# 拦截进 Worker，房间同步必须直达真实服务器。
_live_rooms = {}
_live_lock = threading.Lock()
_LIVE_TTL = 3600          # 1 小时无推送的房间视为过期
_LIVE_MAX_ROOMS = 200


@app.route('/live/push', methods=['POST'])
def live_push():
    data = request.get_json(silent=True) or {}
    room = str(data.get('room') or 'default')[:64]
    state = data.get('state')
    if not isinstance(state, dict):
        return jsonify({'ok': False, 'error': 'missing state'}), 400
    meta = data.get('meta') or {}
    with _live_lock:
        now = time.time()
        if len(_live_rooms) >= _LIVE_MAX_ROOMS:
            for k in [k for k, v in _live_rooms.items() if now - v[0] > _LIVE_TTL]:
                del _live_rooms[k]
        _live_rooms[room] = (now, {'state': state, 'meta': meta, 'ts': now})
    return jsonify({'ok': True})


@app.route('/live/pull')
def live_pull():
    room = str(request.args.get('room') or 'default')[:64]
    with _live_lock:
        entry = _live_rooms.get(room)
    if not entry or time.time() - entry[0] > _LIVE_TTL:
        return jsonify({'ok': True, 'state': None})
    now = time.time()
    # stale 由服务端按自己的时钟判定：跟随端（OBS 另一台机器）时钟可能不同步，
    # 不能用客户端 Date.now() 与服务端 ts 比较来判信号中断。
    return jsonify({'ok': True, 'state': entry[1]['state'],
                    'meta': entry[1]['meta'], 'ts': entry[1]['ts'],
                    'stale': (now - entry[1]['ts']) > 8})


@app.route('/live/commentary', methods=['POST'])
def live_commentary():
    """实时解说词：服务端接本地 Qwen（video_factory 同款），失败回退模板。

    刻意不走 /api/ 前缀：WASM 模式下页面的 fetch('/api/*') 会被本地引擎
    shim 拦截进 Worker，解说请求必须直达真实服务器。
    """
    data = request.get_json(silent=True) or {}
    result = commentary.generate(data)
    return jsonify({'ok': True, **result})


@app.route('/live/reply', methods=['POST'])
def live_reply():
    """观众评论答复：本地 Qwen 生成一句回应，失败回模板。"""
    data = request.get_json(silent=True) or {}
    comment = str(data.get('comment') or '')[:60]
    viewer = str(data.get('viewer') or '')[:12]
    ctx = {
        'opening': str(data.get('opening') or '')[:20],
        'eval_pawns': data.get('eval_pawns'),
    }
    result = commentary.reply_comment(comment, viewer, ctx)
    return jsonify({'ok': True, **result})


# ===== 观众互动：投票走棋 + 场控事件（同样走 /live/ 前缀绕开 WASM shim）=====
_live_votes = {}      # room -> 当前投票轮
_live_pending = {}    # room -> OCR 低置信/未解析的待确认投票
_live_controls = {}   # room -> 最近场控事件列表
_live_draw = {}       # room -> {'status': pending|accepted|rejected, 'by', 'ts', ...}
_DRAW_COOLDOWN = 60.0 # 拒绝后多久才允许同一观众再次提和（秒）

# 观众分组：room -> {viewer: {'team': 'red'|'black', 'ts': float}}
_live_teams = {}
_TEAM_SWITCH_COOLDOWN = 30.0

# ===== 直播自动化状态机（无主播介入）=====
# 所有互动统一进 /live/event，服务端按 PRIORITY + 冷却 决策，返回给页面执行。
# 状态：_live_auto[room] = {
#   'last': {kind: ts},        # 各类型上次执行时间（节流）
#   'pending': [event,...],    # 待执行动作队列（页面取走并 ack）
#   'seq': int,                # 队列版本
#   'vote': {'resign': n, ...} # 自动裁决投票计数
# }
_live_auto = {}
_AUTO_COOLDOWN = {
    'welcome': 3.0, 'like': 2.0, 'follow': 3.0, 'star': 2.0, 'comment': 3.0,
    'gift': 2.0, 'rank': 30.0, 'resign': 8.0, 'draw': 8.0, 'takeback': 8.0,
    'team_join': 1.5, 'move': 1.0,
}
_AUTO_PRIORITY = {'mate': 0, 'resign': 1, 'draw': 2, 'takeback': 2,
                  'team_join': 2, 'move': 3,
                  'gift': 4, 'follow': 4, 'rank': 4,
                  'star': 5, 'like': 5, 'welcome': 6, 'comment': 6}
_AUTO_QUEUE_MAX = 40
_VOTE_COOLDOWN = 3.0  # 同一观众两次投票的最小间隔（秒）
_CONTROL_MAX = 30


def _clean_live_text(s, limit):
    s = str(s or '')
    return ''.join(ch for ch in s if ch.isprintable()).strip()[:limit]


def _vote_state(v, now):
    """投票轮对外快照：tally 按权重计（粉丝×2），另带人数/粉丝票分项。"""
    n = len(v['candidates'])
    tally = [0] * n       # 加权票
    plain = [0] * n       # 人数
    fans = [0] * n        # 粉丝人数
    for item in v['votes'].values():
        p = item['pick']
        if 1 <= p <= n:
            tally[p - 1] += int(item.get('weight') or 1)
            plain[p - 1] += 1
            if item.get('fan'):
                fans[p - 1] += 1
    lead = max(range(n), key=lambda i: tally[i]) if n else -1
    return {
        'ok': True,
        'seq': v['seq'],
        'side': v.get('side'),
        'candidates': v['candidates'],
        'labels': v['labels'],
        'tally': tally,
        'plainTally': plain,
        'fanTally': fans,
        'total': sum(tally),
        'voters': sum(plain),
        'fanTotal': sum(fans),
        'leader': lead if n and tally[lead] > 0 else -1,
        'remaining': max(0.0, v['deadline'] - now),
        'active': now < v['deadline'],
    }


@app.route('/live/vote_round', methods=['POST'])
def live_vote_round():
    """主播页发起一轮投票：候选着法、中文标签、持续秒数。"""
    data = request.get_json(silent=True) or {}
    room = str(data.get('room') or 'default')[:64]
    cands = []
    for c in (data.get('candidates') or []):
        try:
            if not isinstance(c, (list, tuple)) or len(c) < 4:
                continue
            vals = [int(x) for x in c[:4]]
        except (TypeError, ValueError):
            continue
        if (0 <= vals[0] <= 9 and 0 <= vals[1] <= 8 and
                0 <= vals[2] <= 9 and 0 <= vals[3] <= 8):
            cands.append(vals)
    if not cands:
        return jsonify({'ok': False, 'error': 'no valid candidates'}), 400
    cands = cands[:5]
    try:
        duration = max(2.0, min(60.0, float(data.get('duration') or 10)))
    except (TypeError, ValueError):
        duration = 10.0
    labels = [_clean_live_text(x, 12) for x in (data.get('labels') or [])][:len(cands)]
    while len(labels) < len(cands):
        labels.append('着法 %d' % (len(labels) + 1))
    side = str(data.get('side') or '').lower()[:5]
    side = side if side in ('red', 'black') else None
    with _live_lock:
        seq = int((_live_votes.get(room) or {}).get('seq') or 0) + 1
        _live_votes[room] = {
            'seq': seq, 'candidates': cands, 'labels': labels,
            'deadline': time.time() + duration, 'votes': {}, 'side': side,
        }
    return jsonify({'ok': True, 'seq': seq, 'side': side})


_FAN_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                         'data', 'vote_fans.txt')
_fan_cache = {'mtime': None, 'names': set()}


def fan_names():
    """粉丝昵称白名单：data/vote_fans.txt 每行一个昵称（# 开头为注释）。"""
    try:
        mt = os.path.getmtime(_FAN_FILE)
    except OSError:
        return set()
    if _fan_cache['mtime'] == mt:
        return _fan_cache['names']
    names = set()
    try:
        with open(_FAN_FILE, encoding='utf-8') as f:
            for line in f:
                s = line.strip()
                if s and not s.startswith('#'):
                    names.add(s)
    except OSError:
        pass
    _fan_cache.update(mtime=mt, names=names)
    return names


def _norm_label(s):
    s = cn_notation.normalize_cn(s)
    return s.translate(str.maketrans('一二三四五六七八九', '123456789'))


def parse_vote_text(text, labels):
    """从评论文本解析投票意图 → (pick, confidence, reason)。"""
    # NFKC 归一：把全角数字 １２３ 变半角（OCR 对全角很常见）
    s = cn_notation.normalize_cn(_clean_live_text(text, 60))
    if not s:
        return None, 0.0, 'empty'
    m = re.fullmatch(r'(?:选|投|压)?\s*([12345])\s*(?:号|着)?[!！。.]?', s)
    if m:
        return int(m.group(1)), 1.0, 'index'
    ns = _norm_label(s)
    for i, label in enumerate(labels or []):
        nl = _norm_label(label)
        if ns == nl:
            return i + 1, 1.0, 'label'
        if ns and nl and (ns in nl or nl in ns):
            return i + 1, 0.85, 'label_partial'
    return None, 0.0, 'unparsed'


def _cast_vote(room, viewer, pick, fan=False):
    """统一投票入口：同昵称覆盖、限频；粉丝权重 2。"""
    now = time.time()
    with _live_lock:
        v = _live_votes.get(room)
        if not v or now >= v['deadline']:
            return {'ok': False, 'error': 'no active vote'}
        if not (1 <= pick <= len(v['candidates'])):
            return {'ok': False, 'error': 'pick out of range'}
        # 分组对弈轮次：只有该方阵营的观众能投票
        side = v.get('side')
        if side:
            mine = _live_teams.get(room, {}).get(viewer, {}).get('team')
            if mine != side:
                return {'ok': False, 'error': 'wrong_team'}
        old = v['votes'].get(viewer)
        if old and now - old['ts'] < _VOTE_COOLDOWN:
            return {'ok': False, 'error': 'cooldown'}
        v['votes'][viewer] = {
            'pick': pick, 'ts': now,
            'fan': bool(fan), 'weight': 2 if fan else 1,
        }
        if len(v['votes']) > 1000:      # 防内存膨胀
            for k in sorted(v['votes'], key=lambda k: v['votes'][k]['ts'])[:200]:
                del v['votes'][k]
        return _vote_state(v, now)


@app.route('/live/team/join', methods=['POST'])
def live_team_join():
    """观众分组（评论或 H5）：{room, viewer, team: red|black}。同人覆盖，换组有冷却。"""
    data = request.get_json(silent=True) or {}
    room = str(data.get('room') or 'default')[:64]
    viewer = _clean_live_text(data.get('viewer'), 12) or '观众'
    team = str(data.get('team') or '').lower()[:5]
    if team not in ('red', 'black'):
        return jsonify({'ok': False, 'error': 'invalid team'}), 400
    now = time.time()
    with _live_lock:
        teams = _live_teams.setdefault(room, {})
        old = teams.get(viewer)
        if old and old['team'] != team and now - old['ts'] < _TEAM_SWITCH_COOLDOWN:
            left = int(_TEAM_SWITCH_COOLDOWN - (now - old['ts']))
            return jsonify({'ok': False, 'error': 'switch_cooldown', 'seconds': left})
        changed = (not old) or old['team'] != team
        teams[viewer] = {'team': team, 'ts': now}
        counts = {'red': 0, 'black': 0}
        for v in teams.values():
            if v['team'] in counts:
                counts[v['team']] += 1
    return jsonify({'ok': True, 'viewer': viewer, 'team': team,
                    'changed': changed, 'counts': counts})


@app.route('/live/team')
def live_team_state():
    room = str(request.args.get('room') or 'default')[:64]
    viewer = _clean_live_text(request.args.get('viewer'), 12)
    with _live_lock:
        teams = _live_teams.get(room, {})
        counts = {'red': 0, 'black': 0}
        for v in teams.values():
            if v.get('team') in counts:
                counts[v['team']] += 1
        mine = teams.get(viewer, {}).get('team') if viewer else None
    return jsonify({'ok': True, 'counts': counts, 'mine': mine, 'total': len(teams)})


@app.route('/live/vote', methods=['POST'])
def live_vote_cast():
    """观众投票：{room, viewer, pick, fan?}，同人限频。"""
    data = request.get_json(silent=True) or {}
    room = str(data.get('room') or 'default')[:64]
    viewer = _clean_live_text(data.get('viewer'), 12) or '观众'
    try:
        pick = int(data.get('pick'))
    except (TypeError, ValueError):
        return jsonify({'ok': False, 'error': 'bad pick'}), 400
    # H5 页面昵称是自填的：不能因为输入了粉丝昵称就享受 2 倍权重（可冒充）。
    # 只有 OCR 桥接（source='ocr'，服务端侧读取粉丝灯牌/白名单）才认粉丝身份。
    trusted = str(data.get('source') or 'h5')[:16] == 'ocr'
    fan = trusted and (bool(data.get('fan')) or (viewer in fan_names()))
    return jsonify(_cast_vote(room, viewer, pick, fan))


@app.route('/live/vote_from_text', methods=['POST'])
def live_vote_from_text():
    """OCR/弹幕桥接：评论文本→投票；低置信或未识别进待确认队列。"""
    data = request.get_json(silent=True) or {}
    room = str(data.get('room') or 'default')[:64]
    viewer = _clean_live_text(data.get('viewer'), 12) or '观众'
    text = _clean_live_text(data.get('text'), 60)
    try:
        conf = max(0.0, min(1.0, float(data.get('confidence') or 0)))
    except (TypeError, ValueError):
        conf = 0.0
    fan = bool(data.get('fan')) or (viewer in fan_names())
    with _live_lock:
        v = _live_votes.get(room)
        labels = list(v['labels']) if v else []
        seq = int(v['seq']) if v else 0
        active = bool(v and time.time() < v['deadline'])
    if not active:
        # 非投票轮：评论不是投票，绝不入待确认队列（否则平时聊天刷爆队列）
        return jsonify({'ok': True, 'counted': False, 'pending': False,
                        'no_round': True})
    pick, pconf, reason = parse_vote_text(text, labels)
    # 口语招法：「上左马」「拱三兵」→ 标准记谱 → 匹配当前候选标签
    if not pick:
        board = data.get('board')
        if isinstance(board, list) and len(board) == 10:
            stds = chess_colloquial.to_standard(text, board, data.get('side') or 'red')
            for cn in stds:
                p2, c2, r2 = parse_vote_text(cn, labels)
                if p2 and c2 >= 0.8:
                    pick, pconf, reason = p2, c2 * 0.95, 'colloquial:' + cn
                    break
    confidence = conf * pconf
    if pick and confidence >= 0.8:
        out = _cast_vote(room, viewer, pick, fan)
        return jsonify({'ok': True, 'counted': bool(out.get('ok')),
                        'pick': pick, 'confidence': round(confidence, 2), **out})
    item = {'id': '%d-%d' % (int(time.time() * 1000), uuid.uuid4().int % 1000),
            'room': room, 'viewer': viewer, 'text': text, 'pick': pick,
            'confidence': round(confidence, 2), 'reason': reason,
            'fan': fan, 'seq': seq, 'ts': time.time()}
    with _live_lock:
        q = _live_pending.setdefault(room, [])
        q.append(item)
        if len(q) > 30:
            del q[:-30]
    return jsonify({'ok': True, 'counted': False, 'pending': True, 'item': item})


@app.route('/live/vote_pending')
def live_vote_pending():
    room = str(request.args.get('room') or 'default')[:64]
    with _live_lock:
        q = _live_pending.get(room, [])
        now = time.time()
        fresh = [e for e in q if now - e['ts'] <= 120]
        if len(fresh) != len(q):
            _live_pending[room] = fresh
        items = list(fresh)
    return jsonify({'ok': True, 'items': items[-30:]})


@app.route('/live/vote_pending', methods=['POST'])
def live_vote_pending_act():
    data = request.get_json(silent=True) or {}
    room = str(data.get('room') or 'default')[:64]
    pid = str(data.get('id') or '')
    action = str(data.get('action') or 'reject')
    with _live_lock:
        q = _live_pending.get(room, [])
        idx = next((i for i, e in enumerate(q) if e['id'] == pid), -1)
        item = dict(q[idx]) if idx >= 0 else None
        if idx >= 0:
            del q[idx]
    if not item:
        return jsonify({'ok': False, 'error': 'pending item not found'})
    if action != 'approve':
        return jsonify({'ok': True, 'rejected': True})
    try:
        pick = int(data.get('pick') or item.get('pick') or 0)
    except (TypeError, ValueError):
        pick = 0
    if not pick:
        with _live_lock:
            _live_pending.setdefault(room, []).append(item)
        return jsonify({'ok': False, 'error': 'no pick to approve'})

    def restore():
        with _live_lock:
            q = _live_pending.setdefault(room, [])
            q.append(item)
            if len(q) > 30:
                del q[:-30]

    out = _cast_vote(room, item['viewer'], pick,
                     bool(data.get('fan', item.get('fan'))))
    if not out.get('ok'):
        if out.get('error') == 'no active vote':
            # 回合已结束：明确告知「过期」，不能谎报通过成功
            return jsonify({'ok': True, 'expired': True,
                            'error': 'vote round ended'})
        restore()   # 限频等可恢复错误：放回队列让场控重试
        return jsonify({'ok': False, 'error': out.get('error')})
    return jsonify({'ok': True, 'approved': True, 'vote': out})


@app.route('/live/vote')
def live_vote_state():
    room = str(request.args.get('room') or 'default')[:64]
    with _live_lock:
        v = _live_votes.get(room)
        out = _vote_state(v, time.time()) if v else {
            'ok': True, 'seq': 0, 'candidates': [], 'labels': [],
            'tally': [], 'plainTally': [], 'fanTally': [],
            'total': 0, 'voters': 0, 'fanTotal': 0,
            'leader': -1, 'remaining': 0, 'active': False,
        }
    return jsonify(out)


@app.route('/live/control', methods=['POST'])
def live_control_add():
    """场控事件：评论/进房/礼物，主播页/场控台写入，输出端轮询渲染。"""
    data = request.get_json(silent=True) or {}
    room = str(data.get('room') or 'default')[:64]
    typ = str(data.get('type') or 'comment')
    if typ not in ('comment', 'enter', 'gift', 'system'):
        typ = 'comment'
    viewer = _clean_live_text(data.get('viewer'), 12) or '观众'
    text = _clean_live_text(data.get('text'), 60)
    evt = {'id': '%d-%d' % (int(time.time() * 1000), uuid.uuid4().int % 1000),
           'type': typ, 'viewer': viewer, 'text': text, 'ts': time.time()}
    with _live_lock:
        q = _live_controls.setdefault(room, [])
        q.append(evt)
        if len(q) > _CONTROL_MAX:
            del q[:-_CONTROL_MAX]
    return jsonify({'ok': True, 'event': evt})


@app.route('/live/draw', methods=['POST'])
def live_draw_offer():
    """观众提和：{room, viewer, action: offer|withdraw}。状态存房间层，主播端轮询处理。"""
    data = request.get_json(silent=True) or {}
    room = str(data.get('room') or 'default')[:64]
    viewer = _clean_live_text(data.get('viewer'), 12) or '观众'
    action = str(data.get('action') or 'offer')
    now = time.time()
    with _live_lock:
        st = _live_draw.get(room)
        if action == 'withdraw':
            if st and st.get('by') == viewer and st.get('status') == 'pending':
                _live_draw.pop(room, None)
                return jsonify({'ok': True, 'withdrawn': True})
            return jsonify({'ok': True, 'withdrawn': False})
        if st and st.get('status') == 'pending':
            if st.get('by') == viewer:
                return jsonify({'ok': False, 'error': 'already_offered'})
            return jsonify({'ok': False, 'error': 'draw_pending'})
        if st and st.get('status') == 'rejected' \
                and st.get('by') == viewer and now - st.get('ts', 0) < _DRAW_COOLDOWN:
            left = int(_DRAW_COOLDOWN - (now - st['ts']))
            return jsonify({'ok': False, 'error': 'cooldown', 'seconds': left})
        _live_draw[room] = {'status': 'pending', 'by': viewer,
                            'ts': now, 'seq': int((st or {}).get('seq', 0)) + 1}
        out = dict(_live_draw[room])
    return jsonify({'ok': True, 'offer': out})


@app.route('/live/draw')
def live_draw_state():
    room = str(request.args.get('room') or 'default')[:64]
    viewer = _clean_live_text(request.args.get('viewer'), 12)
    with _live_lock:
        out = dict(_live_draw.get(room) or {'status': 'none'})
    if out.get('status') == 'rejected' and viewer and out.get('by') == viewer:
        out['seconds'] = max(0, int(_DRAW_COOLDOWN - (time.time() - out.get('ts', 0))))
    return jsonify({'ok': True, **out})


@app.route('/live/draw/decision', methods=['POST'])
def live_draw_decision():
    """主播决定：{room, action: accept|reject, by}。"""
    data = request.get_json(silent=True) or {}
    room = str(data.get('room') or 'default')[:64]
    action = str(data.get('action') or 'reject')
    if action == 'clear':   # 新开局清理，不给观众显示「被婉拒」
        with _live_lock:
            _live_draw.pop(room, None)
        return jsonify({'ok': True, 'cleared': True})
    if action not in ('accept', 'reject'):
        return jsonify({'ok': False, 'error': 'bad action'}), 400
    with _live_lock:
        st = _live_draw.get(room)
        if not st or st.get('status') != 'pending':
            return jsonify({'ok': False, 'error': 'no pending offer'})
        st['status'] = 'accepted' if action == 'accept' else 'rejected'
        st['decided_by'] = _clean_live_text(data.get('by'), 12) or '主播'
        st['decided_ts'] = time.time()
        out = dict(st)
    return jsonify({'ok': True, 'offer': out})


@app.route('/live/event', methods=['POST'])
def live_event():
    """统一互动事件入口（OCR/观众H5/第三方均可投喂）。

    服务端唯一裁决：按类型节流 + 优先级入队；对 'resign'/'draw' 类做
    「多数票 + 无主播介入」自动裁决，产出动作供页面执行。
    请求：{room, kind, viewer?, text?, value?}
    返回：{ok, accepted, queued, action?}
    """
    data = request.get_json(silent=True) or {}
    room = str(data.get('room') or 'default')[:64]
    kind = str(data.get('kind') or '')
    viewer = _clean_live_text(data.get('viewer'), 12) or '观众'
    text = _clean_live_text(data.get('text'), 60)
    if kind not in _AUTO_COOLDOWN and kind not in ('mate', 'welcome_batch'):
        return jsonify({'ok': False, 'error': 'unknown kind'}), 400
    now = time.time()
    with _live_lock:
        st = _live_auto.setdefault(room, {'last': {}, 'pending': [], 'seq': 0})
        cd = _AUTO_COOLDOWN.get(kind, 0.0)
        # 节流键：认输/求和按 (kind, viewer) ——需要多名观众附议，不能全局节流；
        # 社交事件按 kind 全局节流（防 OCR 多帧刷屏）。
        throttle_key = (kind + '|' + viewer) if kind in ('resign', 'draw', 'takeback') else kind
        if cd and now - st['last'].get(throttle_key, 0) < cd:
            return jsonify({'ok': True, 'accepted': False, 'reason': 'cooldown'})
        # 分组对弈：认输/和棋/悔棋只能由「当前走子方阵营」的观众发起，防对手组作弊
        if kind in ('resign', 'draw', 'takeback'):
            vote_round = _live_votes.get(room) or {}
            side = vote_round.get('side')
            if side:
                mine = _live_teams.get(room, {}).get(viewer, {}).get('team')
                if mine != side:
                    return jsonify({'ok': False, 'error': 'wrong_team',
                                    'hint': '只有当前走子方阵营可以提议'}), 403
        st['last'][throttle_key] = now
        action = None
        if kind in ('resign', 'draw', 'takeback'):
            # 自动裁决：收集 8 秒窗口内的提议人数，>=2 人同意即执行；否则仅提示
            votes = st.setdefault('votes', {})
            bucket = votes.setdefault(kind, {'by': {}, 'ts': now})
            if now - bucket['ts'] > 8:
                bucket = {'by': {}, 'ts': now}
                votes[kind] = bucket
            bucket['by'][viewer] = now
            n = len(bucket['by'])
            if n >= 2:
                action = {'kind': kind + '_execute', 'by': viewer,
                          'count': n, 'text': text, 'ts': now}
                bucket['by'].clear()   # 执行后重置，避免连续触发
                # 清掉本轮刚入队的 pending，避免「还差一位附议」覆盖「已执行」
                st['pending'] = [e for e in st['pending']
                                 if e.get('kind') != kind + '_pending']
            else:
                action = {'kind': kind + '_pending', 'by': viewer,
                          'viewer': viewer, 'count': n, 'text': text, 'ts': now}
        else:
            action = {'kind': kind, 'viewer': viewer, 'text': text, 'ts': now}
        st['pending'].append(action)
        if len(st['pending']) > _AUTO_QUEUE_MAX:
            del st['pending'][:-_AUTO_QUEUE_MAX]
        st['seq'] += 1
        st['last']['_touched'] = now
        # 房间级清理：长时间无事件的状态机/阵营数据回收（避免长跑内存膨胀）
        if len(_live_auto) > 100:
            for k in [k for k, v in _live_auto.items()
                      if now - v.get('last', {}).get('_touched', 0) > 3600]:
                # 只清理确实同时过期、且无活跃投票/阵营的房间
                if _live_votes.get(k, {}).get('deadline', 0) > now:
                    continue
                _live_auto.pop(k, None)
                teams = _live_teams.get(k, {})
                if not teams or now - max(v['ts'] for v in teams.values()) > 3600:
                    _live_teams.pop(k, None)
                if now - _live_draw.get(k, {}).get('ts', 0) > 3600:
                    _live_draw.pop(k, None)
        action['qseq'] = st['seq']   # 队列序号，供前端批量 ack
    return jsonify({'ok': True, 'accepted': True, 'queued': st['seq'],
                    'action': action})


@app.route('/live/event')
def live_event_next():
    """页面取走自动动作（按优先级排序），带 ack 防重复执行。"""
    room = str(request.args.get('room') or 'default')[:64]
    raw = str(request.args.get('ack') or '')
    ack = set()
    for part in raw.split(','):
        try:
            ack.add(int(part))
        except (TypeError, ValueError):
            pass
    with _live_lock:
        st = _live_auto.setdefault(room, {'last': {}, 'pending': [], 'seq': 0})
        if ack:
            # 精确确认：只清掉本次实际返回的 qseq（优先级截断的项保留到下次）
            st['pending'] = [e for e in st['pending'] if int(e.get('qseq', 0)) not in ack]
        items = sorted(st['pending'],
                       key=lambda e: _AUTO_PRIORITY.get(e.get('kind', ''), 9))
        items = items[:10]
    return jsonify({'ok': True, 'seq': st['seq'], 'actions': items})


@app.route('/live/control')
def live_control_list():
    room = str(request.args.get('room') or 'default')[:64]
    try:
        since = float(request.args.get('since') or 0)
    except (TypeError, ValueError):
        since = 0
    with _live_lock:
        events = [e for e in _live_controls.get(room, []) if e['ts'] > since]
    return jsonify({'ok': True, 'events': events})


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
    if os.environ.get('CHESS_TTS_PREWARM', '1').strip().lower() not in ('0', 'false', 'no'):
        threading.Thread(target=_tts_prewarm, daemon=True).start()
    port = int(os.environ.get('CHESS_PORT', '5000'))
    debug = os.environ.get('CHESS_DEBUG', '1').strip().lower() in ('1', 'true', 'yes')
    print("Starting Chinese Chess Server...")
    print("Server running at http://localhost:%d" % port)
    app.run(debug=debug, host='0.0.0.0', port=port, threaded=True)
