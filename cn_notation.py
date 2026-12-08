"""中文记谱 <-> 引擎着法（ICCS/UCI）互转。

红方用汉字数字（炮二平五），黑方用阿拉伯数字（马8进7）；
前后子用「前/后/中」消歧（如 前炮进三）。

坐标约定（与 pro_opening_book 一致）：
  engine board[row][col], row 0 = 红方底线, col 0 = 红方左侧
  红第 n 路 -> col = 9 - n；黑第 n 路 -> col = n - 1
  红方进 = row 增大；黑方进 = row 减小
"""

import re
import unicodedata

PIECE_CN = {
    'K': '帅', 'A': '仕', 'B': '相', 'R': '车', 'H': '马', 'C': '炮', 'P': '兵',
    'k': '将', 'a': '士', 'b': '象', 'r': '车', 'h': '马', 'c': '炮', 'p': '卒',
}
CN_NUM = '一二三四五六七八九'
STEP_PIECES = {'R', 'C', 'P', 'K'}  # 进/退后跟步数；其余跟目标路数

_MOVE_RE = re.compile(
    r'([前后中後])?([帅帥仕相马车炮兵将士象車馬砲卒將])'
    r'([一二三四五六七八九1-9])?([进退平進])([一二三四五六七八九1-9])')


def file_no(side, col):
    """引擎列号 -> 该方路数（1-9）"""
    return 9 - col if side == 'red' else col + 1


def col_of(side, n):
    """该方路数 -> 引擎列号"""
    return 9 - n if side == 'red' else n - 1


def num_str(side, n):
    return CN_NUM[n - 1] if side == 'red' else str(n)


def parse_num(text, side=None):
    """把汉字/阿拉伯数字路数转成整数。"""
    if text in CN_NUM:
        return CN_NUM.index(text) + 1
    if text.isdigit():
        return int(text)
    raise ValueError(f'无法解析数字: {text!r}')


def normalize_cn(text):
    """NFKC（全角数字->半角）、去空格与将军星号。"""
    s = unicodedata.normalize('NFKC', text.strip())
    return re.sub(r'[\s*＊,，。;；]', '', s)


def move_to_cn(board, move):
    """把一步引擎着法转成该局面的中文记谱。"""
    sr, sc, er, ec = move[:4]
    p = board[sr][sc]
    if p == '.':
        raise ValueError(f'起点无子: {move}')
    side = 'red' if p.isupper() else 'black'

    # 必须同兵种且同方（'C' 与 'c' 不可混算），否则初始两炮会被误判为前后炮
    same = [(r, c) for r in range(10) for c in range(9)
            if board[r][c] == p and c == sc]
    prefix = ''
    filepart = num_str(side, file_no(side, sc))
    if len(same) >= 2:
        same.sort(key=lambda x: x[0])  # row 升序
        idx = same.index((sr, sc))
        labels = (['后', '中', '前'] if len(same) == 3 else ['后', '前']) if side == 'red' \
            else (['前', '中', '后'] if len(same) == 3 else ['前', '后'])
        prefix = labels[idx] if idx < len(labels) else ''
        filepart = ''

    if er == sr:
        action = '平'
        target = num_str(side, file_no(side, ec))
    else:
        forward = (er > sr) if side == 'red' else (er < sr)
        action = '进' if forward else '退'
        if p.upper() in STEP_PIECES:
            target = num_str(side, abs(er - sr))
        else:
            target = num_str(side, file_no(side, ec))
    return prefix + PIECE_CN[p] + filepart + action + target


# 古谱网页常混用红黑异体字（红「仕」写成「士」等），统一到同一字形再比较
_GLYPH_ALIAS = str.maketrans({'仕': '士', '相': '象', '帅': '将', '帥': '将',
                              '將': '将', '車': '车', '馬': '马', '砲': '炮',
                              '進': '进', '後': '后'})


_CN2AR = str.maketrans(CN_NUM, '123456789')
_AR2CN = str.maketrans('123456789', CN_NUM)


def _digit_form(text):
    """数字统一成阿拉伯、红黑异体字归一，兼容古谱网页混写。"""
    text = text.translate(_GLYPH_ALIAS)
    return ''.join(str(CN_NUM.index(ch) + 1) if ch in CN_NUM else ch for ch in text)


def _side_form(text, side):
    """按走子方习惯归一数字：红方着法->汉字数字，黑方->阿拉伯，异体字归一。

    与「全部转阿拉伯」不同，此形式保留红黑差异，不会把黑方「马5退7」
    误配成红方「马二进三」的全阿拉伯同形串。
    """
    t = text.translate(_GLYPH_ALIAS)
    return t.translate(_AR2CN) if side == 'red' else t.translate(_CN2AR)


def _piece_side(text):
    """中文着法串的走子方：红方用汉字数字、黑方用阿拉伯数字（记谱惯例）。

    车/马/炮三字红黑通用，无法按字形判断，只能按数字形式。
    """
    if any(ch in CN_NUM for ch in text):
        return 'red'
    if re.search(r'[1-9]', text):
        return 'black'
    return None


# 棋盘字母(大写) -> 中文兵种
_BOARD2CN = {k: v for k, v in PIECE_CN.items() if k.isupper()}
# 进/退目标为「目的地路数」的兵种（车/炮/兵/卒/帅/将的进退目标为步数）
_FILE_TARGET = set('HAB')


def _sem_match(board, mv, piece_d, wfile, waction, wtarget_d, want_side):
    """按棋盘几何语义比较：兵种/源路数/动作/目标，不依赖记谱字符串形式。"""
    sr, sc, er, ec = mv[:4]
    ch = board[sr][sc]
    if ch == '.':
        return False
    is_red = ch.isupper()
    if want_side and (is_red != (want_side == 'red')):
        return False
    if _digit_form(_BOARD2CN[ch.upper()]) != piece_d:
        return False
    if wfile:
        src_file = (9 - sc) if is_red else (sc + 1)
        if str(src_file) != _digit_form(wfile):
            return False
    if sr == er:
        action = '平'
    elif (is_red and er > sr) or (not is_red and er < sr):
        action = '进'
    else:
        action = '退'
    if action != waction:
        return False
    if action == '平' or ch.upper() in _FILE_TARGET:
        target = (9 - ec) if is_red else (ec + 1)
    else:
        target = abs(er - sr)
    return str(target) == wtarget_d


def cn_to_move(board, cn, legal_moves):
    """按中文着法在合法着法里唯一匹配；匹配不到返回 None。

    分层匹配以兼容古谱/棋谱站的数字、字形、简写差异：
      1) 精确匹配
      2) 同方「按方归一」比较（红=汉字数字，黑=阿拉伯），
         避免黑方「马5退7」误配红方「马二进三」
      3) 棋盘语义匹配（源串无 前/后 前缀时）：直接按 兵种/源路数/
         动作/目标 与候选着法的几何属性比较，要求唯一。
         覆盖「炮九进五」省略前后、「炮平三」省略路数等简写
      4) 源串为纯阿拉伯数字时，再试全汉字数字形式
      5) 兜底：全阿拉伯形式（仅当候选唯一时采纳）
    """
    want = normalize_cn(cn)
    for mv in legal_moves:
        if move_to_cn(board, mv) == want:
            return mv
    ws = _piece_side(want)
    for mv in legal_moves:
        got = move_to_cn(board, mv)
        s = _piece_side(got)
        if ws == s and s is not None \
                and _side_form(got, s) == _side_form(want, s):
            return mv
    mw = _MOVE_RE.match(want)
    if mw and not mw.group(1):
        piece_d = _digit_form(mw.group(2))
        wfile = mw.group(3)
        waction = mw.group(4).translate(_GLYPH_ALIAS)
        wtarget_d = _digit_form(mw.group(5))
        cands = []
        for mv in legal_moves:
            if _sem_match(board, mv, piece_d, wfile, waction,
                          wtarget_d, ws):
                cands.append(mv)
        if len(cands) == 1:
            return cands[0]
    if not any(ch in CN_NUM for ch in want):
        want_cn = want.translate(_AR2CN)
        for mv in legal_moves:
            if move_to_cn(board, mv) == want_cn:
                return mv
    want_d = _digit_form(want)
    hit = None
    for mv in legal_moves:
        got = move_to_cn(board, mv)
        # 同方一致性：全阿拉伯归一会把红「帅五平六」与黑「将5平6」
        # 变成同形串，必须走子方一致才允许兜底采纳
        if ws is not None and _piece_side(got) != ws:
            continue
        if _digit_form(got) == want_d:
            if hit is not None:
                return None  # 候选不唯一，拒绝兜底
            hit = mv
    return hit


def extract_moves(text):
    """从含回合编号/评注的文本中按序抽取中文着法字符串。"""
    out = []
    for line in str(text).splitlines():
        # 全角数字（如 马２进３）必须先 NFKC，否则正则匹配不到
        line = unicodedata.normalize('NFKC', line.strip())
        if not line:
            continue
        # 去掉回合编号与常见棋谱注释开头
        line = re.sub(r'^\d+\s*[.．、]\s*', '', line)
        for m in _MOVE_RE.finditer(line):
            prefix, piece, srcfile, action, target = m.groups()
            out.append((prefix or '') + piece + (srcfile or '') + action + target)
    return out


def parse_moves(text):
    """返回 [(着法字符串, 起止位置)]，供错误定位。"""
    out = []
    for line in str(text).splitlines():
        line = unicodedata.normalize('NFKC', line.strip())
        if not line:
            continue
        cleaned = re.sub(r'^\d+\s*[.．、]\s*', '', line)
        for m in _MOVE_RE.finditer(cleaned):
            prefix, piece, srcfile, action, target = m.groups()
            out.append(((prefix or '') + piece + (srcfile or '') + action + target,
                        m.start(), m.end()))
    return out


if __name__ == '__main__':
    import mini_chess as mc
    from pro_opening_book import ProOpeningBook

    g = mc.ChineseChess()
    line = ['b2e2', 'b7e7', 'b0c2', 'b9c7', 'a0a1', 'h7f7',
            'a1f1', 'd9e8', 'e2e1', 'h9g7', 'h2e2', 'i9h9',
            'h0g2', 'h9h3', 'e3e4', 'h3g3', 'g2e3', 'a9b9',
            'e4e5', 'e6e5', 'e2e5', 'e9d9']
    for uci in line:
        mv = ProOpeningBook.uci_to_engine(uci)
        cn = move_to_cn(g.board, mv)
        back = cn_to_move(g.board, cn, g.get_all_legal_moves())
        print(uci, '->', cn, '| 反查', ProOpeningBook.engine_to_uci(back))
        g.make_move(*mv, track_check=False)
