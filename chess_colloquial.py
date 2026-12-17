# -*- coding: utf-8 -*-
"""直播间口语招法 → 标准中文记谱。

观众说的是「上左马」「拱三兵」「飞相」「出车」，不是棋谱的「马二进三」。
本模块把口语描述转成标准记谱，再交给 cn_notation.cn_to_move 做唯一合法匹配。

策略：不用「一句话一条规则」的硬编码，而是「兵种 + 方向 + 目标路/步数」
      的结构化推断，配合棋盘语义（哪边是左、哪个兵还能走）消歧。
"""
from __future__ import annotations

import re

import cn_notation

# 口语动词 → 标准动作字
_VERB = {
    '上': '进', '进': '进', '冲': '进', '拱': '进', '挺': '进', '推': '进',
    '下': '退', '退': '退', '回': '退', '撤': '退',
    '平': '平', '横': '平',
    '飞': '进', '落': '退',       # 相/象
    '出': '进',                   # 车/马出子
}
# 口语兵种 → 棋子字母
_PIECE = {
    '马': 'H', ' horse': 'H', '馬': 'H',
    '炮': 'C', '砲': 'C',
    '车': 'R', '車': 'R',
    '兵': 'P', '卒': 'P', '小兵': 'P',
    '相': 'B', '象': 'B',
    '仕': 'A', '士': 'A',
    '帅': 'K', '將': 'K', '将': 'K',
}
# 中文/阿拉伯数字统一（复用 cn_notation 的解析）
_NUM = cn_notation.CN_NUM

_LEFT_RIGHT = re.compile(r'(左|右|前|后|後)')


def _num(s):
    if not s:
        return None
    try:
        return cn_notation.parse_num(s)
    except ValueError:
        return None


def _file_from_label(label, side, board, piece=None):
    """把「左/右/前/后 + 兵种」解析出起始路号（按走子方视角）。

    棋盘列 col 0..8：红方视角路号 = 9-col（col0=九路），黑方 = col+1。
    「左马」= 走子方视角左边的马 = col 较小（红方路号大）。
    """
    if not label:
        return None
    pieces = []
    for r in range(10):
        for c in range(9):
            p = board[r][c]
            if p and p != '.' and p.upper() in _PIECE.values():
                if piece and p.upper() != piece:
                    continue
                if (side == 'red') == p.isupper():
                    pieces.append((r, c, p.upper()))
    if label in ('左', '右'):
        want = '左' if label == '左' else '右'
        # 按走子方左右：红方左=col 小；黑方左=col 大（黑方路号自右向左）
        if side == 'red':
            pieces.sort(key=lambda x: x[1])
        else:
            pieces.sort(key=lambda x: -x[1])
        return pieces[0][1] if pieces else None
    return None


def to_standard(text, board, side=None):
    """口语 → 标准中文记谱（可能多条候选，交给 cn_to_move 消歧）。

    输入例：'上左马'、'拱三兵'、'飞相'、'出车'、'炮二平五'、'马8进7'
    返回：标准记谱字符串列表，如 ['马九进八', '马二进三']；无法解析返回 []。
    """
    s = cn_notation.normalize_cn(text or '')
    if not s:
        return []
    # 直接就是标准记谱：原样返回（让 cn_to_move 处理）
    if re.fullmatch(r'[前后中後]?[帅帥仕相马车炮兵将士象車馬砲卒將][一二三四五六七八九1-9]?[进退平進][一二三四五六七八九1-9]', s):
        return [s]
    out = []
    # 两种语序：
    #   A 动词+方位+兵种+数字：上左马 / 退右车 / 飞相 / 平炮
    #   B 动词+数字+兵种：拱三兵 / 挺七卒 / 进3兵
    _V = r'([上進冲拱挺推下退回撤平横飞落出])'
    _POS = r'(左|右|前|后|後)?'
    _PC = r'([帅帥仕相马车炮兵将士象車馬砲卒將])'
    _N = r'([一二三四五六七八九1-9])?'
    m = re.fullmatch(_V + _POS + _PC + _N + _N, s)
    if m:
        verb, poslabel, piece_cn, n1, n2 = m.groups()
    else:
        m = re.fullmatch(_V + _N + _PC, s)
        if m:
            verb, n1, piece_cn = m.groups()
            poslabel = n2 = None
        else:
            return out
    piece = _PIECE.get(piece_cn)
    if not piece:
        return out
    action = _VERB.get(verb)
    if not action:
        return out
    # 卒/兵：口语「拱三兵」的三是路数，动作是进一格
    if piece in ('P', 'H', 'R', 'C', 'B', 'A', 'K'):
        if piece == 'P':
            # 兵/卒只能进，n1 当路数，目标步数 1
            file_no = _num(n1)
            if file_no is not None:
                out.append('%s%d进1' % (piece_cn, file_no))
            elif poslabel:
                c = _file_from_label(poslabel, side or 'red', board)
                if c is not None:
                    f = cn_notation.file_no(side or 'red', c)
                    out.append('%s%s进1' % (piece_cn, f))
            else:
                out.append('%s进1' % piece_cn)
        elif piece == 'H':
            # 上左马 = 左边那个马往前跳：先用 poslabel 定源路，目标用 n1/n2
            file_no = _num(n1) or (n2 and _num(n2))
            if poslabel:
                c = _file_from_label(poslabel, side or 'red', board, 'H')
                if c is not None:
                    f = cn_notation.file_no(side or 'red', c)
                    if file_no:
                        out.append('马%s%s%d' % (f, action, file_no))
                    else:
                        # 马没有明确目标：穷举该马的所有合法进着交给 cn_to_move
                        for r in range(10):
                            p = board[r][c]
                            if p and p.upper() == 'H' and ((side or 'red') == 'red') == p.isupper():
                                for er in range(10):
                                    for ec in range(9):
                                        if er == r and ec == c:
                                            continue
                                        if abs(er - r) + abs(ec - c) != 3:
                                            continue
                                        if min(abs(er - r), abs(ec - c)) != 1:
                                            continue
                                        cn = cn_notation.move_to_cn(board, [r, c, er, ec])
                                        # 标准记谱「马八进七」：index 2 才是动作字
                                        if cn and len(cn) >= 3 and cn[2] == action:
                                            out.append(cn)
            elif file_no:
                out.append('马%s%d' % (action, file_no))
        else:
            file_no = _num(n1)
            dest = _num(n2) or file_no
            if file_no is not None and dest is not None:
                out.append('%s%d%s%d' % (piece_cn, file_no, action, dest))
            elif dest is not None:
                out.append('%s%s%d' % (piece_cn, action, dest))
            elif poslabel:
                c = _file_from_label(poslabel, side or 'red', board, piece)
                if c is not None:
                    f = cn_notation.file_no(side or 'red', c)
                    out.append('%s%s%s' % (piece_cn, f, action))
            else:
                # 「飞相」「上仕」等无路号：枚举该兵种所有合法前进着，交给 cn_to_move 消歧
                for r in range(10):
                    for c in range(9):
                        p = board[r][c]
                        if not p or p == '.' or p.upper() != piece:
                            continue
                        if ((side or 'red') == 'red') != p.isupper():
                            continue
                        for er in range(10):
                            for ec in range(9):
                                if er == r and ec == c:
                                    continue
                                if piece in ('B', 'A') and abs(er - r) == 2 and abs(ec - c) == 2:
                                    cn = cn_notation.move_to_cn(board, [r, c, er, ec])
                                    if cn and len(cn) >= 3 and cn[2] == action:
                                        out.append(cn)
                                elif piece == 'R' and (er == r or ec == c):
                                    cn = cn_notation.move_to_cn(board, [r, c, er, ec])
                                    if cn and len(cn) >= 3 and cn[2] == action:
                                        out.append(cn)
    return list(dict.fromkeys(out))


def match_move(text, legal_moves, board, side=None):
    """口语文本 → 合法着法（唯一匹配），失败返回 None。"""
    for cn in to_standard(text, board, side):
        mv = cn_notation.cn_to_move(board, cn, legal_moves)
        if mv:
            return mv
    return None
