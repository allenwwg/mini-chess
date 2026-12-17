# -*- coding: utf-8 -*-
"""象棋直播·实时解说词生成。

接 video_factory 同款本地 Qwen：llama.cpp 提供的 OpenAI 兼容接口
（默认 http://172.28.8.209:11436/v1，模型 qwen38-local；连接参数与
video_factory/config.py 保持一致，可用环境变量覆盖）。

直播场景与出片管线的差异：
  - 出片（script_gen.py）要整段 JSON 剧本、600s 超时；
  - 直播解说只要一句话（<=28 字）、15s 超时，超时/失败必须回退本地
    模板，保证解说条永不空窗。
"""
from __future__ import annotations

import json
import os
import random
import re
import sys
import time
import urllib.error
import urllib.request

QWEN_BASE_URL = os.getenv('QWEN_BASE_URL', 'http://172.28.8.209:11436/v1').rstrip('/')
QWEN_MODEL = os.getenv('QWEN_MODEL', 'qwen4-35b-a3b')
QWEN_API_KEY = os.getenv('QWEN_API_KEY', 'ZLzYyeHbAW1Q93cvXKfxhoERNTS0mqJs')
QWEN_TIMEOUT = int(os.getenv('QWEN_TIMEOUT', '15'))

# 身份问题固定快答：不走 Qwen，避免模型冒充真人主播或临场乱编
_IDENTITY_RE = re.compile(
    r'(你是谁|你叫什么|叫什么名字|你是人吗|你是真人吗|你是机器人|'
    r'你是\s*ai|你是人工智能|你是主播吗|你是模型吗|你是不是人)',
    re.I,
)
_IDENTITY_REPLY = '我是本直播间的AI象棋解说助手，负责讲棋和互动播报。'

STYLE_DESC = {
    'pro': '专业冷静，像电视讲棋嘉宾，一句话点明局面要点',
    'passion': '激情澎湃，像体育比赛现场解说，短促有力有感染力',
    'humor': '幽默风趣，带一点轻松调侃，但不低俗不冒犯',
}

EVENT_DESC = {
    'move': '平稳推进的一手，请照常点评',
    'periodic': '对局进行中，请对当前局面做一个简短点评',
    'capture': '刚刚发生了吃子，点评这次交锋',
    'check': '刚刚形成了将军，点评这一威胁',
    'blunder': '刚刚这一手是明显失误（疑问手/败着），点评其后果',
    'brilliant': '刚刚这一手是好棋/妙手，点评其精彩之处',
    'mate': '对局刚刚结束，做一个收尾点评',
}

SYSTEM_PROMPT = (
    '你是中国象棋直播的实时解说员。规则：\n'
    '1. 只输出一句解说词，不超过28个字；\n'
    '2. 不输出引号、换行、emoji、任何前后缀或解释；\n'
    '3. 口语化、有画面感，棋子可用「车马炮兵」等简称；\n'
    '4. 风格：{style}。'
)

WINNER_TEXT = {'red': '红方胜', 'black': '黑方胜', 'draw': '和棋'}


def _short(s, n=12):
    s = str(s or '').strip()
    return s[:n]


def _build_user(ctx):
    parts = []
    red = _short(ctx.get('red')) or '红方'
    black = _short(ctx.get('black')) or '黑方'
    parts.append('对阵：%s(红) vs %s(黑)' % (red, black))
    if ctx.get('opening'):
        parts.append('开局：%s' % _short(ctx['opening'], 20))
    parts.append('当前第 %s 手' % (ctx.get('move_no') or '?'))
    moves = ctx.get('moves_cn') or []
    if moves:
        parts.append('最近着法：' + '、'.join(_short(m, 8) for m in moves[-8:]))
    if ctx.get('last_move_cn'):
        parts.append('最新一手：%s' % _short(ctx['last_move_cn'], 8))
    ev = ctx.get('eval_pawns')
    try:
        if ev is not None and ev != '':
            parts.append('引擎评估：红方 %+.1f 兵（正数红优、负数黑优）' % float(ev))
    except (TypeError, ValueError):
        pass
    parts.append('事件：%s' % EVENT_DESC.get(ctx.get('event'), EVENT_DESC['move']))
    if ctx.get('winner') in WINNER_TEXT:
        parts.append('结果：%s' % WINNER_TEXT[ctx['winner']])
    return '。'.join(parts) + '。请只输出一句解说词。'


def _ask_qwen(user, style):
    payload = {
        'model': QWEN_MODEL,
        'messages': [
            {
                'role': 'system',
                'content': SYSTEM_PROMPT.format(
                    style=STYLE_DESC.get(style, STYLE_DESC['passion'])),
            },
            {'role': 'user', 'content': user},
        ],
        'temperature': 0.8,
        # qwen4-35b-a3b 是推理模型（响应带 reasoning_content，推理也计费在
        # completion 里）：96 会被推理吃光导致正文为空，必须给足预算
        'max_tokens': 512,
    }
    req = urllib.request.Request(
        QWEN_BASE_URL + '/chat/completions',
        data=json.dumps(payload).encode('utf-8'),
        headers={
            'Content-Type': 'application/json',
            'Authorization': 'Bearer ' + QWEN_API_KEY,
        },
        method='POST',
    )
    with urllib.request.urlopen(req, timeout=QWEN_TIMEOUT) as resp:
        data = json.load(resp)
    msg = (data.get('choices') or [{}])[0].get('message') or {}
    text = (msg.get('content') or '').strip()
    # 清理模型偶发的引号/换行/多余后缀
    text = text.strip().strip('「」『』"\'“”‘’ ').splitlines()[0].strip()
    if not text:
        # 推理模型可能把预算全花在 reasoning_content 上（正文为空）
        raise ValueError('qwen commentary empty content (reasoning consumed budget)')
    if len(text) > 80:
        raise ValueError('qwen commentary too long: %r' % (text[:80],))
    return text


_TPL = {
    'capture': ['吃子！短兵相接了。', '这一吃，局面更乱了。', '吃子！双方都不手软。'],
    'check': ['将军！这一下来得突然。', '将军！得先应将了。', '将起来了，小心应对。'],
    'brilliant': ['好棋！这一步走得漂亮！', '妙手！局面一下子打开了。', '漂亮！这一手有水平。'],
    'blunder': ['哎呀，这步出问题了！', '失误了，局势要变天。', '这步漏了，代价不小。'],
    'mate': ['对局结束，赢得精彩！', '胜负已分，这局很有看点。'],
    'red_ahead': ['红方现在握有主动。', '红方占优，看能不能稳住。', '红方的棋好下一些。'],
    'black_ahead': ['黑方反先，红方压力不小。', '黑方局势不错，步步紧逼。', '黑方下得更积极。'],
    'even': ['局面还很胶着。', '双方都在试探。', '对局还在僵持阶段。', '这一段走得很谨慎。'],
}


def _template(ctx):
    ev = ctx.get('eval_pawns')
    try:
        evf = float(ev) if ev is not None and ev != '' else 0.0
    except (TypeError, ValueError):
        evf = 0.0
    e = ctx.get('event')
    if e == 'mate' and ctx.get('winner') in WINNER_TEXT:
        w = WINNER_TEXT[ctx['winner']]
        return '%s！恭喜%s。' % (w, '红方' if ctx['winner'] == 'red' else
                                ('黑方' if ctx['winner'] == 'black' else '双方'))
    if e in _TPL and e != 'mate':
        return random.choice(_TPL[e])
    if evf >= 0.8:
        return random.choice(_TPL['red_ahead'])
    if evf <= -0.8:
        return random.choice(_TPL['black_ahead'])
    return random.choice(_TPL['even'])


def reply_comment(comment, viewer, context=None):
    """观众评论答复：一句简短、亲切的直播回应（<=28 字）。

    与 generate() 共用 Qwen 连接与熔断；失败回模板。
    """
    global _QWEN_DOWN_UNTIL
    ctx = context or {}
    who = _short(viewer, 12) or '这位观众'
    text = _short(comment, 60)
    if not text:
        return {'text': '欢迎留言！', 'source': 'template'}
    if _IDENTITY_RE.search(text):
        return {'text': _IDENTITY_REPLY, 'source': 'identity'}
    if time.time() < _QWEN_DOWN_UNTIL:
        return {'text': _template_reply(who, text), 'source': 'template'}
    sys_prompt = (
        '你是中国象棋直播间的AI解说助手，不是真人主播。规则：\n'
        '1. 只输出一句回应观众评论的话，不超过28个字；\n'
        '2. 不输出引号、换行、emoji、任何前后缀或解释；\n'
        '3. 语气亲切、口语化；可结合局势，但不要编造具体着法；\n'
        '4. 观众问身份时明确说是AI解说助手，绝不冒充真人；\n'
        '5. 不回答与象棋/直播无关的问题，礼貌带过。'
    )
    user = '观众「%s」说：%s' % (who, text)
    if ctx.get('opening'):
        user += '。当前开局：%s' % _short(ctx['opening'], 20)
    if ctx.get('eval_pawns') is not None:
        try:
            user += '。引擎评估红方 %+.1f 兵' % float(ctx['eval_pawns'])
        except (TypeError, ValueError):
            pass
    ev = {'type': 'comment'}
    payload = {
        'model': QWEN_MODEL,
        'messages': [
            {'role': 'system', 'content': sys_prompt},
            {'role': 'user', 'content': user},
        ],
        'temperature': 0.8,
        'max_tokens': 512,
    }
    req = urllib.request.Request(
        QWEN_BASE_URL + '/chat/completions',
        data=json.dumps(payload).encode('utf-8'),
        headers={'Content-Type': 'application/json',
                 'Authorization': 'Bearer ' + QWEN_API_KEY},
        method='POST')
    try:
        with urllib.request.urlopen(req, timeout=QWEN_TIMEOUT) as resp:
            data = json.load(resp)
        msg = (data.get('choices') or [{}])[0].get('message') or {}
        reply = (msg.get('content') or '').strip().strip('「」『』"\'“”‘’ ').splitlines()[0].strip()
        if not reply or len(reply) > 60:
            raise ValueError('qwen reply invalid: %r' % (reply[:60],))
        return {'text': reply, 'source': 'qwen'}
    except Exception as exc:  # noqa: BLE001
        _QWEN_DOWN_UNTIL = time.time() + 120.0
        try:
            print('[commentary] reply failed (%s), fallback template' % exc,
                  file=sys.stderr)
        except Exception:
            pass
        return {'text': _template_reply(who, text), 'source': 'template'}


def _template_reply(who, text):
    generic = ['谢谢%s的支持！' % who, '%s说得有道理！' % who,
               '欢迎%s，一起看棋！' % who, '好眼力，%s！' % who]
    if any(k in text for k in ('好', '妙', '漂亮', '厉害', '牛')):
        return ['谢谢%s夸奖！' % who, '你也看出这步的妙处了，%s！' % who]
    if any(k in text for k in ('谁', '什么', '怎么', '为什么', '？', '?')):
        return ['这个问题问得好，稍后给大家讲讲。', '先看好棋，一会儿聊这个。']
    return generic


# Qwen 熔断：失败后 120s 内不再尝试（连接黑洞一次 ~2s，直播解说等不起）
_QWEN_DOWN_UNTIL = 0.0


def generate(ctx):
    """生成一条解说词。返回 {'text': str, 'source': 'qwen'|'template'}。

    任何异常（Qwen 宕机/超时/返回非文本）都回退模板，绝不向上抛错。
    """
    global _QWEN_DOWN_UNTIL
    ctx = ctx or {}
    style = ctx.get('style') or 'passion'
    if time.time() < _QWEN_DOWN_UNTIL:
        return {'text': _template(ctx), 'source': 'template'}
    try:
        text = _ask_qwen(_build_user(ctx), style)
        return {'text': text, 'source': 'qwen'}
    except Exception as exc:  # noqa: BLE001 —— 直播兜底优先于严格异常分类
        _QWEN_DOWN_UNTIL = time.time() + 120.0
        try:
            print('[commentary] qwen failed (%s), fallback to template (circuit open 120s)' % exc,
                  file=sys.stderr)
        except Exception:
            pass
        return {'text': _template(ctx), 'source': 'template'}
