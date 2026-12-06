import time
from time import time as _time
import random
import pickle
import sys
import re
import unicodedata
from collections import defaultdict
import threading
from copy import deepcopy
from libc.stdlib cimport malloc, free
from libc.string cimport memset

# Windows 控制台默认 GBK：✓/✗/emoji 会抛 UnicodeEncodeError 中断对局。
# 保留控制台原有编码（中文仍可正常显示），仅把不可编码字符替换为 ?。
if hasattr(sys.stdout, 'reconfigure'):
    try:
        sys.stdout.reconfigure(errors='replace')
    except (ValueError, OSError):
        pass

# Import opening book
try:
    from opening_book import OpeningBook
    OPENING_BOOK_AVAILABLE = True
except ImportError:
    OPENING_BOOK_AVAILABLE = False
    print("Warning: opening_book.py not found. Opening book disabled.")

# 职业开局库 (51,101 局面, 源自 Eleeye BOOK.DAT)
try:
    from pro_opening_book import ProOpeningBook
    PRO_BOOK_AVAILABLE = True
except ImportError:
    PRO_BOOK_AVAILABLE = False
    print("Warning: pro_opening_book.py not found. Pro opening book disabled.")

# 残局库 (CDB 云库, searqu.com; 带本地缓存与超时降级)
try:
    from endgame_book import EndgameBook
    EGTB_AVAILABLE = True
except ImportError:
    EGTB_AVAILABLE = False
    print("Warning: endgame_book.py not found. Endgame book disabled.")

# 位置价值表是纯静态数据，模块级缓存一次即可
_POSITION_TABLES_CACHE = None

# P0: 棋子价值表是纯静态常量，原 get_piece_values() 在每个节点/叶子新建 dict。
# 调用方只读 .get()，共享同一实例安全。
_PIECE_VALUES = {
    'K': 10000, 'k': 10000,
    'R': 500, 'r': 500,
    'H': 300, 'h': 300,
    'C': 300, 'c': 300,
    'B': 200, 'b': 200,
    'A': 200, 'a': 200,
    'P': 100, 'p': 100,
}

# P3-A: 按 abs(编码) 索引的棋子价值 (索引0=空, 1=K 2=A 3=B 4=R 5=H 6=C 7=P)
cdef int _PV[8]
_PV[0] = 0; _PV[1] = 10000; _PV[2] = 200; _PV[3] = 200
_PV[4] = 500; _PV[5] = 300; _PV[6] = 300; _PV[7] = 100

# ===== M2c: incremental material + PST =====
# PST 以 C 数组常驻，索引=abs(piece code)，红方视角 [row][col]；黑方镜像 row=9-row，
# 与 m1 get_position_value 的 table[9-row][col] 语义逐位一致。
# 唯一填充闸门 = recalc_zobrist（init_board / load_game / set_board 均经此），
# 之后搜索期 make_move/undo_move 只做 O(1) 增减。
cdef int _PST[8][10][9]
cdef bint _PST_READY = False

cdef void _ensure_pst(object eng):
    global _PST_READY
    cdef int a, r, c
    cdef str key
    cdef object tables, tbl
    if _PST_READY:
        return
    tables = eng.get_position_tables()
    for a in range(1, 8):
        if a == 1: key = 'K'
        elif a == 2: key = 'A'
        elif a == 3: key = 'B'
        elif a == 4: key = 'R'
        elif a == 5: key = 'H'
        elif a == 6: key = 'C'
        else: key = 'P'
        tbl = tables[key]
        for r in range(10):
            for c in range(9):
                _PST[a][r][c] = tbl[r][c]
    _PST_READY = True


cdef inline int _piece_contrib(int v, int r, int c) noexcept nogil:
    """m1 evaluate_board 中单子的带符号 (子力+位置) 贡献。"""
    cdef int a, pst, s
    if v == 0:
        return 0
    a = v if v > 0 else -v
    pst = _PST[a][r][c] if v > 0 else _PST[a][9 - r][c]
    s = _PV[a] + pst
    return s if v > 0 else -s


# P3-A: 棋子 str <-> 整数编码 (0=空, +1..+7 红, -1..-7 黑)
# ord: K=75 A=65 B=66 R=82 H=72 C=67 P=80 / 小写 +32
cdef inline int _pc(char p) noexcept nogil:
    if p == 0: return 0
    if p < 97:  # 大写红子
        if p == 75: return 1   # K
        if p == 65: return 2   # A
        if p == 66: return 3   # B
        if p == 82: return 4   # R
        if p == 72: return 5   # H
        if p == 67: return 6   # C
        if p == 80: return 7   # P
        return 0               # '.'(46) 等
    if p == 107: return -1  # k
    if p == 97: return -2   # a
    if p == 98: return -3   # b
    if p == 114: return -4  # r
    if p == 104: return -5  # h
    if p == 99: return -6   # c
    if p == 112: return -7  # p
    return 0

cdef inline char _cp(int v) noexcept nogil:
    cdef int a
    cdef char c
    if v == 0: return 46  # '.'
    a = v if v > 0 else -v
    if a == 1: c = 75
    elif a == 2: c = 65
    elif a == 3: c = 66
    elif a == 4: c = 82
    elif a == 5: c = 72
    elif a == 6: c = 67
    else: c = 80
    if v < 0: return c + 32
    return c


# ===== R5: code 索引 Zobrist（与 init_zobrist_table(seed 42) 逐值一致，模块级只建一次）
# idx: 1..7 = 黑(code -7..-1)，8 = '.'，9..15 = 红(code 1..7)；idx 0 未用 =====
cdef unsigned long long _ZB[16][90]


cdef inline unsigned int _zbi(signed char c) noexcept nogil:
    """piece code -> _ZB 索引（红 1..7 -> 9..15，黑 -1..-7 -> 1..7，0 -> 8）。"""
    if c > 0:
        return 8 + c
    if c < 0:
        return -c
    return 8


def _init_r5_zb():
    import random as _rnd
    _rnd.seed(42)
    _tbl = {}
    for _p in ['K', 'A', 'B', 'R', 'H', 'C', 'P', 'k', 'a', 'b', 'r', 'h', 'c', 'p', '.']:
        _tbl[_p] = [[_rnd.getrandbits(64) for _ in range(9)] for _ in range(10)]
    for _i in range(10):
        for _j in range(9):
            _s = _i * 9 + _j
            _ZB[8][_s] = _tbl['.'][_i][_j]
            for _c in range(1, 8):
                _ZB[8 + _c][_s] = _tbl['KABRHCP'[_c - 1]][_i][_j]
                _ZB[_c][_s] = _tbl['kabrhcp'[_c - 1]][_i][_j]


_init_r5_zb()


_ANSI_RE = re.compile(r'\x1b\[[0-9;]*m')


def display_width(text):
    """终端实际列宽：ANSI 序列算 0 列，全角/宽字符算 2 列，其余算 1 列。"""
    text = _ANSI_RE.sub('', text)
    width = 0
    for ch in text:
        width += 2 if unicodedata.east_asian_width(ch) in ('F', 'W') else 1
    return width


def pad_cell(text, width=3):
    """把单元格补齐到固定显示宽度（居中），保证中英文棋子列对齐。"""
    gap = width - display_width(text)
    if gap <= 0:
        return text
    left = gap // 2
    return ' ' * left + text + ' ' * (gap - left)


# ===== D10: TT 定长数组（替换 dict 条目分配；模块级常量/结构/兼容视图） =====
DEF TT_SIZE = 262144  # 2^18 slots; slot = key & (TT_SIZE-1)


cdef struct TTEntry:
    unsigned long long key
    double value
    int depth
    int flag          # 0=EXACT 1=LOWER 2=UPPER
    int age
    int value_is_int  # 1 => probe 还原为 int（保真原 dict 版 int 值类型）
    int has_move
    int used
    signed char sr, sc, er, ec


class _TTView(object):
    """dict-like 兼容视图（外部工具用法：= {} 归 setter 清空、.clear()、len()、
    in、[]、keys()/items()/dict() 拷贝均可用）。"""
    __slots__ = ('_eng',)

    def __init__(self, eng):
        self._eng = eng

    def clear(self):
        self._eng._tt_clear()

    def __len__(self):
        return self._eng._tt_count()

    def __contains__(self, key):
        return self._eng._tt_has(key)

    def __getitem__(self, key):
        d = self._eng._tt_get(key)
        if d is None:
            raise KeyError(key)
        return d

    def keys(self):
        return self._eng._tt_keys()

    def items(self):
        return [(k, self._eng._tt_get(k)) for k in self._eng._tt_keys()]

    def __iter__(self):
        return iter(self._eng._tt_keys())


def _mv2t(m):
    """A4: 打包走法 (sr|sc<<4|er<<8|ec<<12) -> (sr,sc,er,ec) 元组（公开边界解包用）。"""
    return (m & 15, (m >> 4) & 15, (m >> 8) & 15, (m >> 12) & 15)


# ============================================================================
# M2a: static pregenerated attack / move tables (generation side only).
# ElephantEye-style bit-rank / bit-file pregen.  On a 10x9 board the full rank
# (9-bit) and file (10-bit) occupancy index is already the minimal O(1) index;
# a 64-bit-style magic multiplier cannot compress 512/1024 distinct patterns,
# so direct occupancy indexing is used (same O(1) lookup, zero collisions).
# No state structure is changed (that is M2b): tables are module-level C arrays
# built once at import and only read by the movegen / attack helpers below.
# ============================================================================
cdef int _RR[9][512]      # rook right : col c, row occupancy -> 9-bit col mask (incl 1st blocker)
cdef int _RL[9][512]      # rook left
cdef int _RD[10][1024]    # rook down  : row r, col occupancy -> 10-bit row mask (incl 1st blocker)
cdef int _RU[10][1024]    # rook up
cdef int _CR[9][512]      # cannon right: quiet squares before screen + first piece behind it
cdef int _CL[9][512]      # cannon left
cdef int _CD[10][1024]    # cannon down
cdef int _CU[10][1024]    # cannon up
cdef int _BIT_OF[1024]    # power-of-two value -> bit index
cdef int _HIGH_OF[1024]   # arbitrary mask -> index of highest set bit
cdef int _KN_DEST[90][8]  # knight forward destination (square or -1), ordered by step table
cdef int _KN_LEG[90][8]   # knight forward leg square (or -1)
cdef int _KN_SRC[90][8]   # knight reverse source square (or -1)
cdef int _KN_SLEG[90][8]  # knight reverse leg square (or -1)
cdef int _BP_DEST[90][4]  # bishop forward destination / eye
cdef int _BP_EYE[90][4]
cdef int _BP_SRC[90][4]   # bishop reverse source / eye
cdef int _BP_SLEG[90][4]
cdef int _KG_RED[90][4]   # king palace-filtered destinations
cdef int _KG_BLK[90][4]
cdef int _AD_RED[90][4]   # advisor palace-filtered destinations
cdef int _AD_BLK[90][4]
cdef int _PW_RED[90][3]   # pawn: forward, side+1, side-1 (side entries -1 before river)
cdef int _PW_BLK[90][3]


cdef void _init_tables():
    cdef int c, o, j, k, r, s, m, scr, nr, nc, lr, lc
    cdef int sr, sc, er, ec
    cdef int drs8[8]
    cdef int dcs8[8]
    cdef int ldr8[8]
    cdef int ldc8[8]
    cdef int bdrs[4]
    cdef int bdcs[4]
    cdef int kdrs[4]
    cdef int kdcs[4]
    cdef int adrs[4]
    cdef int adcs[4]

    # bit index helpers
    for j in range(1024):
        _BIT_OF[j] = 0
        _HIGH_OF[j] = -1
    for k in range(10):
        _BIT_OF[1 << k] = k
    for j in range(1, 1024):
        _HIGH_OF[j] = _HIGH_OF[j >> 1] + 1

    # rank tables: index = occupancy of the 9 columns of that row
    for c in range(9):
        for o in range(512):
            m = 0
            for j in range(c + 1, 9):
                m |= 1 << j
                if (o >> j) & 1:
                    break
            _RR[c][o] = m
            m = 0
            for j in range(c - 1, -1, -1):
                m |= 1 << j
                if (o >> j) & 1:
                    break
            _RL[c][o] = m
            scr = -1
            for j in range(c + 1, 9):
                if (o >> j) & 1:
                    scr = j
                    break
            m = 0
            if scr < 0:
                for j in range(c + 1, 9):
                    m |= 1 << j
            else:
                for j in range(c + 1, scr):
                    m |= 1 << j
                for j in range(scr + 1, 9):
                    if (o >> j) & 1:
                        m |= 1 << j
                        break
            _CR[c][o] = m
            scr = -1
            for j in range(c - 1, -1, -1):
                if (o >> j) & 1:
                    scr = j
                    break
            m = 0
            if scr < 0:
                for j in range(c - 1, -1, -1):
                    m |= 1 << j
            else:
                for j in range(c - 1, scr, -1):
                    m |= 1 << j
                for j in range(scr - 1, -1, -1):
                    if (o >> j) & 1:
                        m |= 1 << j
                        break
            _CL[c][o] = m

    # file tables: index = occupancy of the 10 rows of that column
    for r in range(10):
        for o in range(1024):
            m = 0
            for j in range(r + 1, 10):
                m |= 1 << j
                if (o >> j) & 1:
                    break
            _RD[r][o] = m
            m = 0
            for j in range(r - 1, -1, -1):
                m |= 1 << j
                if (o >> j) & 1:
                    break
            _RU[r][o] = m
            scr = -1
            for j in range(r + 1, 10):
                if (o >> j) & 1:
                    scr = j
                    break
            m = 0
            if scr < 0:
                for j in range(r + 1, 10):
                    m |= 1 << j
            else:
                for j in range(r + 1, scr):
                    m |= 1 << j
                for j in range(scr + 1, 10):
                    if (o >> j) & 1:
                        m |= 1 << j
                        break
            _CD[r][o] = m
            scr = -1
            for j in range(r - 1, -1, -1):
                if (o >> j) & 1:
                    scr = j
                    break
            m = 0
            if scr < 0:
                for j in range(r - 1, -1, -1):
                    m |= 1 << j
            else:
                for j in range(r - 1, scr, -1):
                    m |= 1 << j
                for j in range(scr - 1, -1, -1):
                    if (o >> j) & 1:
                        m |= 1 << j
                        break
            _CU[r][o] = m

    # knight step / leg offsets (same order as m1 get_knight_moves)
    drs8[0]=-2; drs8[1]=-2; drs8[2]=-1; drs8[3]=-1; drs8[4]=1; drs8[5]=1; drs8[6]=2; drs8[7]=2
    dcs8[0]=-1; dcs8[1]=1; dcs8[2]=-2; dcs8[3]=2; dcs8[4]=-2; dcs8[5]=2; dcs8[6]=-1; dcs8[7]=1
    ldr8[0]=-1; ldr8[1]=-1; ldr8[2]=0; ldr8[3]=0; ldr8[4]=0; ldr8[5]=0; ldr8[6]=1; ldr8[7]=1
    ldc8[0]=0; ldc8[1]=0; ldc8[2]=-1; ldc8[3]=1; ldc8[4]=-1; ldc8[5]=1; ldc8[6]=0; ldc8[7]=0
    for s in range(90):
        r = s // 9
        c = s - r * 9
        for k in range(8):
            nr = r + drs8[k]; nc = c + dcs8[k]
            lr = r + ldr8[k]; lc = c + ldc8[k]
            if 0 <= nr < 10 and 0 <= nc < 9:
                _KN_DEST[s][k] = nr * 9 + nc
            else:
                _KN_DEST[s][k] = -1
            if 0 <= lr < 10 and 0 <= lc < 9:
                _KN_LEG[s][k] = lr * 9 + lc
            else:
                _KN_LEG[s][k] = -1
            # reverse: source = target - step ; leg = source + leg_offset
            sr = r - drs8[k]; sc = c - dcs8[k]
            lr = sr + ldr8[k]; lc = sc + ldc8[k]
            if 0 <= sr < 10 and 0 <= sc < 9:
                _KN_SRC[s][k] = sr * 9 + sc
            else:
                _KN_SRC[s][k] = -1
            if 0 <= lr < 10 and 0 <= lc < 9:
                _KN_SLEG[s][k] = lr * 9 + lc
            else:
                _KN_SLEG[s][k] = -1

    # bishop step / eye offsets
    bdrs[0]=-2; bdrs[1]=-2; bdrs[2]=2; bdrs[3]=2
    bdcs[0]=-2; bdcs[1]=2; bdcs[2]=-2; bdcs[3]=2
    for s in range(90):
        r = s // 9
        c = s - r * 9
        for k in range(4):
            nr = r + bdrs[k]; nc = c + bdcs[k]
            er = r + bdrs[k] // 2; ec = c + bdcs[k] // 2
            if 0 <= nr < 10 and 0 <= nc < 9:
                _BP_DEST[s][k] = nr * 9 + nc
            else:
                _BP_DEST[s][k] = -1
            if 0 <= er < 10 and 0 <= ec < 9:
                _BP_EYE[s][k] = er * 9 + ec
            else:
                _BP_EYE[s][k] = -1
            sr = r - bdrs[k]; sc = c - bdcs[k]
            er = sr + bdrs[k] // 2; ec = sc + bdcs[k] // 2
            if 0 <= sr < 10 and 0 <= sc < 9:
                _BP_SRC[s][k] = sr * 9 + sc
            else:
                _BP_SRC[s][k] = -1
            if 0 <= er < 10 and 0 <= ec < 9:
                _BP_SLEG[s][k] = er * 9 + ec
            else:
                _BP_SLEG[s][k] = -1

    # king / advisor / palace steps
    kdrs[0]=0; kdrs[1]=1; kdrs[2]=0; kdrs[3]=-1
    kdcs[0]=1; kdcs[1]=0; kdcs[2]=-1; kdcs[3]=0
    adrs[0]=-1; adrs[1]=-1; adrs[2]=1; adrs[3]=1
    adcs[0]=-1; adcs[1]=1; adcs[2]=-1; adcs[3]=1
    for s in range(90):
        r = s // 9
        c = s - r * 9
        for k in range(4):
            nr = r + kdrs[k]; nc = c + kdcs[k]
            if 0 <= nr <= 2 and 3 <= nc <= 5:
                _KG_RED[s][k] = nr * 9 + nc
            else:
                _KG_RED[s][k] = -1
            if 7 <= nr <= 9 and 3 <= nc <= 5:
                _KG_BLK[s][k] = nr * 9 + nc
            else:
                _KG_BLK[s][k] = -1
            nr = r + adrs[k]; nc = c + adcs[k]
            if 0 <= nr <= 2 and 3 <= nc <= 5:
                _AD_RED[s][k] = nr * 9 + nc
            else:
                _AD_RED[s][k] = -1
            if 7 <= nr <= 9 and 3 <= nc <= 5:
                _AD_BLK[s][k] = nr * 9 + nc
            else:
                _AD_BLK[s][k] = -1
        # pawn: forward, side+1, side-1 (side only after crossing river)
        nr = r + 1
        _PW_RED[s][0] = nr * 9 + c if 0 <= nr < 10 else -1
        nr = r - 1
        _PW_BLK[s][0] = nr * 9 + c if 0 <= nr < 10 else -1
        if r >= 5:
            _PW_RED[s][1] = r * 9 + (c + 1) if c + 1 < 9 else -1
            _PW_RED[s][2] = r * 9 + (c - 1) if c - 1 >= 0 else -1
        else:
            _PW_RED[s][1] = -1
            _PW_RED[s][2] = -1
        if r <= 4:
            _PW_BLK[s][1] = r * 9 + (c + 1) if c + 1 < 9 else -1
            _PW_BLK[s][2] = r * 9 + (c - 1) if c - 1 >= 0 else -1
        else:
            _PW_BLK[s][1] = -1
            _PW_BLK[s][2] = -1


_init_tables()


cdef inline void _emit_cols(ChineseChess self, int r, int c, int mask, bint asc,
                            bint up, list moves) except *:
    cdef int b, j, t
    if asc:
        while mask:
            b = mask & -mask
            j = _BIT_OF[b]
            mask ^= b
            t = self._cb[r][j]
            if t != 0 and ((t > 0) == up):
                continue
            moves.append(r | (c << 4) | (r << 8) | (j << 12))
    else:
        while mask:
            j = _HIGH_OF[mask]
            mask ^= (1 << j)
            t = self._cb[r][j]
            if t != 0 and ((t > 0) == up):
                continue
            moves.append(r | (c << 4) | (r << 8) | (j << 12))


cdef inline void _emit_rows(ChineseChess self, int r, int c, int mask, bint asc,
                            bint up, list moves) except *:
    cdef int b, i, t
    if asc:
        while mask:
            b = mask & -mask
            i = _BIT_OF[b]
            mask ^= b
            t = self._cb[i][c]
            if t != 0 and ((t > 0) == up):
                continue
            moves.append(r | (c << 4) | (i << 8) | (c << 12))
    else:
        while mask:
            i = _HIGH_OF[mask]
            mask ^= (1 << i)
            t = self._cb[i][c]
            if t != 0 and ((t > 0) == up):
                continue
            moves.append(r | (c << 4) | (i << 8) | (c << 12))


cdef inline void _emit_steps(ChineseChess self, int r, int c, int *dest, int n,
                             bint up, bint king, list moves) except *:
    cdef int k, d, nr, nc, t
    for k in range(n):
        d = dest[k]
        if d < 0:
            continue
        nr = d // 9
        nc = d - nr * 9
        t = self._cb[nr][nc]
        if t != 0 and ((t > 0) == up):
            continue
        if king and self.kings_face_each_other_after_move(r, c, nr, nc):
            continue
        moves.append(r | (c << 4) | (nr << 8) | (nc << 12))


# ===== CAPONLY: emit captures only, same order as get_piece_moves then filter =====
cdef inline void _cap_cols(ChineseChess self, int r, int c, int mask, bint asc,
                           bint up, list moves) except *:
    cdef int b, j, t
    if asc:
        while mask:
            b = mask & -mask
            j = _BIT_OF[b]
            mask ^= b
            t = self._cb[r][j]
            if t == 0 or ((t > 0) == up):
                continue
            moves.append(r | (c << 4) | (r << 8) | (j << 12))
    else:
        while mask:
            j = _HIGH_OF[mask]
            mask ^= (1 << j)
            t = self._cb[r][j]
            if t == 0 or ((t > 0) == up):
                continue
            moves.append(r | (c << 4) | (r << 8) | (j << 12))


cdef inline void _cap_rows(ChineseChess self, int r, int c, int mask, bint asc,
                           bint up, list moves) except *:
    cdef int b, i, t
    if asc:
        while mask:
            b = mask & -mask
            i = _BIT_OF[b]
            mask ^= b
            t = self._cb[i][c]
            if t == 0 or ((t > 0) == up):
                continue
            moves.append(r | (c << 4) | (i << 8) | (c << 12))
    else:
        while mask:
            i = _HIGH_OF[mask]
            mask ^= (1 << i)
            t = self._cb[i][c]
            if t == 0 or ((t > 0) == up):
                continue
            moves.append(r | (c << 4) | (i << 8) | (c << 12))


cdef inline void _cap_steps(ChineseChess self, int r, int c, int *dest, int n,
                            bint up, bint king, list moves) except *:
    cdef int k, d, nr, nc, t
    for k in range(n):
        d = dest[k]
        if d < 0:
            continue
        nr = d // 9
        nc = d - nr * 9
        t = self._cb[nr][nc]
        if t == 0 or ((t > 0) == up):
            continue
        if king and self.kings_face_each_other_after_move(r, c, nr, nc):
            continue
        moves.append(r | (c << 4) | (nr << 8) | (nc << 12))


# ===== R1: buffer versions of the CAPONLY capture emitters (same order) =====
cdef inline void _cap_cols_buf(ChineseChess self, int r, int c, int mask, bint asc,
                               bint up, unsigned int* buf, int* n) except *:
    cdef int b, j, t
    if asc:
        while mask:
            b = mask & -mask
            j = _BIT_OF[b]
            mask ^= b
            t = self._cb[r][j]
            if t == 0 or ((t > 0) == up):
                continue
            if n[0] < 1024:
                buf[n[0]] = r | (c << 4) | (r << 8) | (j << 12)
                n[0] += 1
    else:
        while mask:
            j = _HIGH_OF[mask]
            mask ^= (1 << j)
            t = self._cb[r][j]
            if t == 0 or ((t > 0) == up):
                continue
            if n[0] < 1024:
                buf[n[0]] = r | (c << 4) | (r << 8) | (j << 12)
                n[0] += 1


cdef inline void _cap_rows_buf(ChineseChess self, int r, int c, int mask, bint asc,
                               bint up, unsigned int* buf, int* n) except *:
    cdef int b, i, t
    if asc:
        while mask:
            b = mask & -mask
            i = _BIT_OF[b]
            mask ^= b
            t = self._cb[i][c]
            if t == 0 or ((t > 0) == up):
                continue
            if n[0] < 1024:
                buf[n[0]] = r | (c << 4) | (i << 8) | (c << 12)
                n[0] += 1
    else:
        while mask:
            i = _HIGH_OF[mask]
            mask ^= (1 << i)
            t = self._cb[i][c]
            if t == 0 or ((t > 0) == up):
                continue
            if n[0] < 1024:
                buf[n[0]] = r | (c << 4) | (i << 8) | (c << 12)
                n[0] += 1


cdef inline void _cap_steps_buf(ChineseChess self, int r, int c, int *dest, int n,
                                bint up, bint king, unsigned int* buf, int* cnt) except *:
    cdef int k, d, nr, nc, t
    for k in range(n):
        d = dest[k]
        if d < 0:
            continue
        nr = d // 9
        nc = d - nr * 9
        t = self._cb[nr][nc]
        if t == 0 or ((t > 0) == up):
            continue
        if king and self.kings_face_each_other_after_move(r, c, nr, nc):
            continue
        if cnt[0] < 1024:
            buf[cnt[0]] = r | (c << 4) | (nr << 8) | (nc << 12)
            cnt[0] += 1


# ===== M2atk: 90-bit attack mask helpers (rebuild from incremental _RO/_CO) =====
cdef inline void _atk_set(unsigned long long* out, int s) noexcept nogil:
    out[s >> 6] |= (<unsigned long long>1) << (s & 63)


cdef inline bint _atk_has(unsigned long long lo, unsigned long long hi, int s) noexcept nogil:
    if s < 64:
        return ((lo >> s) & 1) != 0
    return ((hi >> (s - 64)) & 1) != 0


# ===== EVALINC: emit packed moves into a preallocated C buffer (no Python list) =====
cdef inline void _gen_cols(ChineseChess self, int r, int c, int mask, bint asc,
                           bint up, unsigned int* buf, int* n) except *:
    cdef int b, j, t
    if asc:
        while mask:
            b = mask & -mask
            j = _BIT_OF[b]
            mask ^= b
            t = self._cb[r][j]
            if t != 0 and ((t > 0) == up):
                continue
            if n[0] < 1024:
                buf[n[0]] = r | (c << 4) | (r << 8) | (j << 12)
                n[0] += 1
    else:
        while mask:
            j = _HIGH_OF[mask]
            mask ^= (1 << j)
            t = self._cb[r][j]
            if t != 0 and ((t > 0) == up):
                continue
            if n[0] < 1024:
                buf[n[0]] = r | (c << 4) | (r << 8) | (j << 12)
                n[0] += 1


cdef inline void _gen_rows(ChineseChess self, int r, int c, int mask, bint asc,
                           bint up, unsigned int* buf, int* n) except *:
    cdef int b, i, t
    if asc:
        while mask:
            b = mask & -mask
            i = _BIT_OF[b]
            mask ^= b
            t = self._cb[i][c]
            if t != 0 and ((t > 0) == up):
                continue
            if n[0] < 1024:
                buf[n[0]] = r | (c << 4) | (i << 8) | (c << 12)
                n[0] += 1
    else:
        while mask:
            i = _HIGH_OF[mask]
            mask ^= (1 << i)
            t = self._cb[i][c]
            if t != 0 and ((t > 0) == up):
                continue
            if n[0] < 1024:
                buf[n[0]] = r | (c << 4) | (i << 8) | (c << 12)
                n[0] += 1


cdef inline void _gen_steps(ChineseChess self, int r, int c, int *dest, int k,
                            bint up, bint king, unsigned int* buf, int* n) except *:
    cdef int q, d, nr, nc, t
    for q in range(k):
        d = dest[q]
        if d < 0:
            continue
        nr = d // 9
        nc = d - nr * 9
        t = self._cb[nr][nc]
        if t != 0 and ((t > 0) == up):
            continue
        if king and self.kings_face_each_other_after_move(r, c, nr, nc):
            continue
        if n[0] < 1024:
            buf[n[0]] = r | (c << 4) | (nr << 8) | (nc << 12)
            n[0] += 1


# ===== EVALINC: incremental piece bookkeeping for four eval terms =====
cdef inline void _eval_add_piece(ChineseChess self, int code, int s) noexcept:
    cdef int ci, a, col
    if code == 0:
        return
    ci = 0 if code > 0 else 1
    a = code if code > 0 else -code
    col = s % 9
    if a == 7:
        self._pawn_col[ci][col] += 1
    elif a == 4:
        self._rook_col[ci][col] += 1
        if self._n_rook[ci] < 4:
            self._rook_sq[ci][self._n_rook[ci]] = s
            self._n_rook[ci] += 1
    elif a == 5:
        if self._n_horse[ci] < 4:
            self._horse_sq[ci][self._n_horse[ci]] = s
            self._n_horse[ci] += 1
    elif a == 6:
        if self._n_cannon[ci] < 4:
            self._cannon_sq[ci][self._n_cannon[ci]] = s
            self._n_cannon[ci] += 1


cdef inline void _eval_del_piece(ChineseChess self, int code, int s) noexcept:
    cdef int ci, a, col, k, n
    if code == 0:
        return
    ci = 0 if code > 0 else 1
    a = code if code > 0 else -code
    col = s % 9
    if a == 7:
        self._pawn_col[ci][col] -= 1
    elif a == 4:
        self._rook_col[ci][col] -= 1
        n = self._n_rook[ci]
        for k in range(n):
            if self._rook_sq[ci][k] == s:
                self._rook_sq[ci][k] = self._rook_sq[ci][n - 1]
                self._n_rook[ci] = n - 1
                break
    elif a == 5:
        n = self._n_horse[ci]
        for k in range(n):
            if self._horse_sq[ci][k] == s:
                self._horse_sq[ci][k] = self._horse_sq[ci][n - 1]
                self._n_horse[ci] = n - 1
                break
    elif a == 6:
        n = self._n_cannon[ci]
        for k in range(n):
            if self._cannon_sq[ci][k] == s:
                self._cannon_sq[ci][k] = self._cannon_sq[ci][n - 1]
                self._n_cannon[ci] = n - 1
                break


cdef inline void _atk_cols(ChineseChess self, int r, int c, int mask, bint asc,
                           bint up, unsigned long long* out) noexcept:
    cdef int b, j, t
    if asc:
        while mask:
            b = mask & -mask
            j = _BIT_OF[b]
            mask ^= b
            t = self._cb[r][j]
            if t != 0 and ((t > 0) == up):
                continue
            _atk_set(out, r * 9 + j)
    else:
        while mask:
            j = _HIGH_OF[mask]
            mask ^= (1 << j)
            t = self._cb[r][j]
            if t != 0 and ((t > 0) == up):
                continue
            _atk_set(out, r * 9 + j)


cdef inline void _atk_rows(ChineseChess self, int r, int c, int mask, bint asc,
                           bint up, unsigned long long* out) noexcept:
    cdef int b, i, t
    if asc:
        while mask:
            b = mask & -mask
            i = _BIT_OF[b]
            mask ^= b
            t = self._cb[i][c]
            if t != 0 and ((t > 0) == up):
                continue
            _atk_set(out, i * 9 + c)
    else:
        while mask:
            i = _HIGH_OF[mask]
            mask ^= (1 << i)
            t = self._cb[i][c]
            if t != 0 and ((t > 0) == up):
                continue
            _atk_set(out, i * 9 + c)


cdef inline void _atk_steps(ChineseChess self, int r, int c, int *dest, int n,
                            bint up, bint king, unsigned long long* out) except *:
    cdef int k, d, nr, nc, t
    for k in range(n):
        d = dest[k]
        if d < 0:
            continue
        nr = d // 9
        nc = d - nr * 9
        t = self._cb[nr][nc]
        if t != 0 and ((t > 0) == up):
            continue
        if king and self.kings_face_each_other_after_move(r, c, nr, nc):
            continue
        _atk_set(out, d)


# ===== M2b: incremental state helpers (occupancy already in m2a tables) =====
# 64-bit trailing-zero via 16-bit chunk table (MSVC-safe, no intrinsics).
cdef int _CTZ16[65536]

cdef void _init_ctz():
    cdef int k
    for k in range(65536):
        _CTZ16[k] = 0
    for k in range(16):
        _CTZ16[1 << k] = k

_init_ctz()


cdef inline int _ctz64(unsigned long long x) noexcept nogil:
    cdef unsigned int c
    c = <unsigned int>(x & 0xFFFFULL)
    if c:
        return _CTZ16[c]
    c = <unsigned int>((x >> 16) & 0xFFFFULL)
    if c:
        return 16 + _CTZ16[c]
    c = <unsigned int>((x >> 32) & 0xFFFFULL)
    if c:
        return 32 + _CTZ16[c]
    c = <unsigned int>((x >> 48) & 0xFFFFULL)
    return 48 + _CTZ16[c]


cdef inline void _bb_set(unsigned long long bb[2], int s) noexcept nogil:
    bb[s >> 6] |= (<unsigned long long>1) << (s & 63)


cdef inline void _bb_clear(unsigned long long bb[2], int s) noexcept nogil:
    bb[s >> 6] &= ~((<unsigned long long>1) << (s & 63))


cdef class ChineseChess:
    # 将死分数量级需远大于子力总和(初始约 3200*2=6400), 且 quiescence 同源
    MATE_VALUE = 100000

    # ===== P2: cdef class 属性类型化 =====
    # public 让外部脚本(tools/_diag_*.py, chess_server)仍可 setattr；
    # __dict__ 兜底保留对方法的 monkeypatch 能力(_diag_strperf 等)。
    # board/current_player 等容器与字符串保持 Python 对象语义，仅属性槽位为 C 字段。
    cdef dict __dict__
    cdef object __weakref__   # 对齐 PY 原类的弱引用能力（main 裁决 a）
    # 棋盘与对局状态
    cdef public list board
    cdef public str current_player
    cdef public list move_history
    cdef public object last_move
    cdef public list position_history
    # R3: position_history 的 O(1) count 镜像（dict key=走子前 zobrist int）。
    # make/undo 与 position_history 严格同步；仅供搜索热路径判重。
    cdef dict _pos_count
    # R6: C 级重复簿记——搜索热路径（_make_move_c/_undo_move_c）不再跨
    # Python dict/list 边界；公开 make/undo 双写保持两侧严格一致。
    # _zkey_c=C 级 zobrist key；_ph=走子前 key 栈；_rk/_rc/_ru=开地址判重表
    #（_ru: 0=空 1=在用 2=墓碑）。
    cdef unsigned long long _zkey_c
    cdef unsigned long long _ph[8192]
    cdef int _ph_len
    cdef unsigned long long _rk[1048576]
    cdef int _rc[1048576]
    cdef unsigned char _ru[1048576]
    # R5: killer/history 的 C 数组（搜索热路径唯一事实源；公开属性 killer_moves/
    # history_table 保留为兼容镜像，不再驱动搜索）。_km: 0=none（packed move 恒非 0）；
    # _hist: int64（与旧 dict 版 int 算术逐位一致，保 value-neutral）。
    # 棋盘 10x9：packed move = sr|sc<<4|er<<8|ec<<12，最大 9|8<<4|9<<8|8<<12=34816，
    # 故 history 表须 2^16=65536 槽（4096 槽会静默丢掉 er/sc 高位走法的 history）。
    cdef unsigned int[128] _km
    cdef long long[65536] _hist
    cdef public list check_history
    cdef public list halfmove_history
    cdef public int halfmove_clock
    cdef public int natural_limit_plies
    # AI 设置与开关
    cdef public bint ai_enabled
    cdef public int search_depth
    cdef public double thinking_time
    cdef public bint use_cache
    cdef public bint use_mate_score
    cdef public bint use_full_time_budget
    cdef public bint use_tt_flag_fix
    cdef public bint use_control_eval
    cdef public str display_mode
    cdef public bint use_delta_pruning
    cdef public bint use_mobility_eval
    cdef public object threat_hanging_scale
    cdef public bint threat_exclude_king
    cdef public bint use_king_check_penalty
    cdef public int delta_margin
    cdef public int delta_min_window
    cdef public bint fix_nmp_min_window
    cdef public bint use_root_best_ordering
    cdef public bint progressive_aspiration
    cdef public bint unify_mate_ply
    cdef public bint clear_tt_on_new_game
    # 性能统计
    cdef public long long nodes_searched
    cdef public double search_start_time
    cdef public dict last_search_stats
    # Zobrist / TT（key 必须 Python int 无符号语义，绝不 C 整型）
    cdef public dict zobrist_table
    # D10: TT 定长数组（transposition_table 为兼容视图，见 property）
    cdef TTEntry* _tt
    cdef int _tt_mask
    cdef int _tt_size
    cdef object _tt_view
    cdef public int search_generation
    cdef public object tt_lock
    cdef public object _zobrist_key
    # P3-A: board 整数编码镜像 (0=空, +1..+7 红 K/A/B/R/H/C/P, -1..-7 黑)
    # self.board (str list) 仍是 I/O/load_game 唯一真值源；_cb 仅作计算镜像。
    cdef signed char _cb[10][9]
    # M2c: 红黑子力+位置价值的增量和 (red - black)，由 recalc_zobrist 全量重建、
    # make_move/undo_move O(1) 维护；evaluate_board 直接读它替代 90 格全盘扫描。
    cdef public int _mat_pst_score
    # M2b: incremental occupancy state. _RO[r] = 9-bit row occupancy, _CO[c] =
    # 10-bit column occupancy; _BB[0/1] = red/black 90-bit piece bitboards
    # (2 x uint64 words); cached king squares avoid 90-cell scans.
    cdef int _RO[10]
    cdef int _CO[9]
    cdef unsigned long long _BB[2][2]
    cdef int _KR, _KC, _BR, _BC
    # M2atk: 90-bit attack masks (2 x uint64 per side), rebuilt per eval from
    # incremental _RO/_CO + M2a pregen tables (no Python move lists / sets).
    cdef unsigned long long _atk_red[2]
    cdef unsigned long long _atk_black[2]
    # EVALINC: piece columns/lists maintained by make/undo for the four
    # full-board-scan eval terms (rook files, connected rooks, horse-cannon
    # coordination, pawn structure). ci=0 red, 1 black.
    cdef int _pawn_col[2][9]
    cdef int _rook_col[2][9]
    cdef int _rook_sq[2][4]
    cdef int _n_rook[2]
    cdef int _horse_sq[2][4]
    cdef int _n_horse[2]
    cdef int _cannon_sq[2][4]
    cdef int _n_cannon[2]
    # EVALINC: preallocated move buffer for zero-allocation legal move generation.
    # R1: kept for the PUBLIC path only (get_all_legal_moves / perft / root list
    # materialization). The search hot path uses the per-ply buffers below.
    cdef unsigned int _mvbuf[1024]
    # R1: per-ply move buffers. Each recursion level owns ply -> _mvbufs[ply], so
    # a node's move list survives deeper recursion without materializing a Python
    # list. 64 plies cover search_depth + 16 extensions + 10 quiescence for any
    # realistic depth; ply >= 64 defensively falls back to the list path.
    cdef unsigned int _mvbufs[64][1024]
    cdef public object _effective_time_limit
    cdef public bint stop_requested
    # 搜索辅助表
    cdef public int max_ply
    cdef public list killer_moves
    cdef public dict history_table
    cdef public int max_quiescence_depth
    # 开局/残局库
    cdef public object opening_book
    cdef public bint use_opening_book
    cdef public object pro_book
    cdef public bint use_pro_book
    cdef public object endgame_book
    cdef public bint use_endgame_book
    cdef public int egtb_piece_limit

    def __dealloc__(self):
        if self._tt != NULL:
            free(self._tt)
            self._tt = NULL

    def __init__(self):
        # D10: TT 定长数组一次性分配（生命周期=实例）
        self._tt = <TTEntry*>malloc(sizeof(TTEntry) * TT_SIZE)
        if self._tt == NULL:
            raise MemoryError('TT array alloc failed')
        memset(self._tt, 0, sizeof(TTEntry) * TT_SIZE)
        self._tt_mask = TT_SIZE - 1
        self._tt_size = TT_SIZE
        self._tt_view = None
        # 棋盘表示 (10行×9列)
        self.board = [['.' for _ in range(9)] for _ in range(10)]
        self.current_player = 'red'  # 'red' 或 'black'
        self.move_history = []
        self.last_move = None  # 记录最后一次移动，用于高亮显示
        self.resigned_loser = None  # 认输方（'red'/'black'）；None=未认输

        # AI设置
        self.ai_enabled = True
        # search_depth 作为迭代加深的"上限", 由时间预算决定实际深度。
        # 原值为 3: 搜完 3 层即停, 5 秒预算只用 65%, 白白浪费 => 提到 6。
        self.search_depth = 6
        self.thinking_time = 5.0
        self.use_cache = True

        # 将死分数开关: True=将死返回 ±(MATE-ply) 且合并到走法检查(省两次全量生成)。
        # False=旧行为(将死返回普通评估分), 供 A/B 对照。
        self.use_mate_score = True

        # 时间预算开关: True=用满用户设定时间(仅按复杂度小幅调节)。
        # False=旧行为(开局x0.7、前10手x0.5 双重削减, 5秒只剩1.75秒), 供 A/B 对照。
        self.use_full_time_budget = True

        # 软时间早停开关: True=完整搜完 soft_min_depth 层且 best move 与上一层相同后,
        # 在软时间(自适应预算 * soft_time_factor)处提前返回, 不再把预算跑满;
        # 硬时间(adaptive_time)仍是上限, 保证"时间准确"。False=旧行为(总是跑满预算)。
        # 默认 False 以保 A/B 与冻结基准不变; UI 路径在 engine_pool.new_game 里置 True。
        self.use_soft_time = False
        self.soft_time_factor = 0.5   # 软时间 = 自适应预算 * 此系数
        self.soft_min_depth = 2       # 至少完整搜完这么多层才允许早停

        # TT flag 修复开关: True=用函数入口的原始窗口判定 EXACT/LOWER/UPPER。
        # False=旧行为(用循环中被更新过的 alpha/beta 判定, 会把精确值误标为上界), 供 A/B。
        self.use_tt_flag_fix = True

        # 中心控制评估开关: True=按"攻击控制"计分(有信息量), False=旧"占据"式(中局恒0)。
        self.use_control_eval = True

        # 显示设置
        self.display_mode = 'chinese'  # 'chinese' 或 'english'

        # 性能统计（供 UI 展示：思考时间/速度/深度）
        self.nodes_searched = 0
        self.search_start_time = 0
        self.last_search_stats = {'source': 'none', 'time': 0.0, 'nodes': 0,
                                  'depth': 0, 'nps': 0}

        # Zobrist哈希表
        self.zobrist_table = self.init_zobrist_table()
        self.search_generation = 0  # Track age of TT entries for better replacement
        self.tt_lock = threading.Lock()  # Lock for thread-safe TT access

        # 当前搜索实际生效的时间预算（由自适应时间管理设置）。
        # alpha_beta/quiescence 用它做超时检查；None 时回退到 thinking_time。
        self._effective_time_limit = None

        # UCI stop：置 True 后搜索在下一个检查点返回当前最佳着法（uci_interface 使用）
        self.stop_requested = False

        # 位置历史（用于检测重复）
        self.position_history = []
        self._pos_count = {}

        # 长将检测：与 position_history / move_history 平行的每步记录 (走子方, 是否将军对方)
        self.check_history = []

        # 自然限着：无吃子且无兵/卒前进的连续半回合数，达到上限判和。
        # 中国象棋规程为 60 回合（=120 半回合）。撤销时需同步回退。
        self.halfmove_clock = 0
        self.halfmove_history = []
        self.natural_limit_plies = 120

        # 静态搜索剪枝开关。实测在本引擎绝对分口径下 delta pruning 反而增加
        # 约 23% 节点（剪枝改变搜索树形状、降低 TT 命中率），故默认关闭，仅留作对照。
        self.use_delta_pruning = False
        # 机动性评估开关。 mobility 项需两次全量合法走法生成（约 38% 叶子开销），
        # 但权重仅 5、分数贡献极小；默认关闭以提速，可用开关做 A/B 对照。
        self.use_mobility_eval = False
        # 威胁惩罚系数：审计发现原 0.3 且含将帅(10000)导致威胁项 std 523 压过子力 134。
        # 默认用收敛值；设 None 表示沿用旧行为(0.3, 含将帅)供 A/B。
        self.threat_hanging_scale = 0.1
        self.threat_exclude_king = True
        # king_safety 里的静态"被将军 -200"惩罚：将军应由搜索层将死/quiescence 处理，
        # 静态评估重复罚分且叶子节点多一次 is_in_check。默认关闭，开关供 A/B。
        self.use_king_check_penalty = False
        # delta pruning 参数：仅在宽窗口启用，避免 PVS/LMR 零窗口 re-search 反增节点
        self.delta_margin = 200
        self.delta_min_window = 1000

        # ===== P0 搜索增强开关（新增，均可用开关回退做同代码单变量 A/B）=====
        # #1 Null Move 极小方零窗口：旧代码极小方用 (beta-1,beta) 探测却按 <=alpha 裁剪，
        #    裁剪几乎失效。True=极小方改用 (alpha,alpha+1) 对称零窗口。
        self.fix_nmp_min_window = True
        # #2 根着法跨层复用：上一层 best_move 置于下一层根搜索首位，改善排序。
        self.use_root_best_ordering = True
        # #2b Aspiration 渐进加窗：失败时按方向扩窗再试，而非整层直接全窗口重搜。
        self.progressive_aspiration = True
        # #3 将死距离口径统一：quiescence 传入绝对 ply，与 alpha_beta 同源。
        #    旧代码 quiescence 用自身局部 depth，杀棋分与主线不可比。
        self.unify_mate_ply = True
        # #4 新局清理搜索缓存：init_board 时清 TT/killer/history/位置历史，
        #    避免同一实例连续多局时旧局缓存污染。
        self.clear_tt_on_new_game = True

        # Killer moves: [ply][killer_index] - 存储每层的2个killer moves
        self.max_ply = 64
        self.killer_moves = [[None, None] for _ in range(self.max_ply)]

        # History heuristic: 记录走法的历史得分
        self.history_table = {}

        # Quiescence搜索深度限制
        self.max_quiescence_depth = 10

        # Opening book
        if OPENING_BOOK_AVAILABLE:
            self.opening_book = OpeningBook()
            self.use_opening_book = True
        else:
            self.opening_book = None
            self.use_opening_book = False

        # 职业开局库 (优先于手写库)
        if PRO_BOOK_AVAILABLE:
            self.pro_book = ProOpeningBook()
            self.use_pro_book = self.pro_book.loaded
        else:
            self.pro_book = None
            self.use_pro_book = False

        # 残局库 (子力 <= 阈值时查询 CDB)
        if EGTB_AVAILABLE:
            self.endgame_book = EndgameBook()
            self.use_endgame_book = True
            self.egtb_piece_limit = 12  # 不含将帅的总子力阈值
        else:
            self.endgame_book = None
            self.use_endgame_book = False
            self.egtb_piece_limit = 0

        self.init_board()

    def init_zobrist_table(self):
        """初始化Zobrist哈希表"""
        random.seed(42)  # 固定种子保证可重现
        table = {}
        pieces = ['K', 'A', 'B', 'R', 'H', 'C', 'P',
                  'k', 'a', 'b', 'r', 'h', 'c', 'p', '.']
        for piece in pieces:
            table[piece] = [[random.getrandbits(64) for _ in range(9)] for _ in range(10)]
        return table

    ZOBRIST_SIDE = 0x9E3779B97F4A7C15

    def recalc_zobrist(self):
        """全盘重算 Zobrist（只在 init_board / load_game / FEN 加载后调用）。
        P3-A: 同时从 self.board 真值源重建 _cb 镜像。
        """
        cdef int i, j, s, ci, v2
        cdef int total = 0
        cdef char ch
        key = 0
        zt = self.zobrist_table
        _ensure_pst(self)
        # M2b: rebuild incremental state from the board truth source.
        for i in range(10):
            self._RO[i] = 0
        for j in range(9):
            self._CO[j] = 0
        self._BB[0][0] = 0; self._BB[0][1] = 0
        self._BB[1][0] = 0; self._BB[1][1] = 0
        self._KR = -1; self._KC = -1; self._BR = -1; self._BC = -1
        # EVALINC: full rebuild only here (never from make/undo).
        for ci in range(2):
            self._n_rook[ci] = 0
            self._n_horse[ci] = 0
            self._n_cannon[ci] = 0
            for j in range(9):
                self._pawn_col[ci][j] = 0
                self._rook_col[ci][j] = 0
        for i in range(10):
            for j in range(9):
                ch = <char>ord(self.board[i][j])
                v2 = _pc(ch)
                self._cb[i][j] = v2
                total += _piece_contrib(v2, i, j)
                if v2 != 0:
                    s = i * 9 + j
                    ci = 0 if v2 > 0 else 1
                    _eval_add_piece(self, v2, s)
                    _bb_set(self._BB[ci], s)
                    self._RO[i] |= 1 << j
                    self._CO[j] |= 1 << i
                    if v2 == 1:
                        self._KR = i; self._KC = j
                    elif v2 == -1:
                        self._BR = i; self._BC = j
                key ^= zt[self.board[i][j]][i][j]
        self._mat_pst_score = total
        # 同一棋盘、不同走棋方是不同局面：不区分会导致 TT 键碰撞。
        if self.current_player == 'black':
            key ^= self.ZOBRIST_SIDE
        self._zobrist_key = key
        self._zkey_c = <unsigned long long>key  # R6: 同步 C 侧 key
        return key

    cpdef get_zobrist_key(self):
        """当前 Zobrist 哈希（O(1)，由 make_move/undo_move 增量维护）。
        R2: def->cpdef，搜索热路径 C 内调用不再跨 Python 边界。"""
        return self._zobrist_key

    def _mirror_snapshot(self):
        """P3 诊断专用：返回 _cb 镜像的 tuple-of-tuple，供镜像一致性自检。
        不进生产热路径（仅 tools/_p3_mirror_check.py 调用）。
        """
        cdef int i, j
        return tuple(tuple(self._cb[i][j] for j in range(9)) for i in range(10))

    # ===== D10: TT 定长数组实现（语义对齐原 dict 版，消除逐条 dict 分配） =====
    def _tt_clear(self):
        if self._tt != NULL:
            memset(self._tt, 0, sizeof(TTEntry) * self._tt_size)

    def tt_capacity(self):
        return self._tt_size

    def _tt_count(self):
        cdef int i, n = 0
        for i in range(self._tt_size):
            if self._tt[i].used:
                n += 1
        return n

    def _tt_has(self, key):
        cdef unsigned long long k = key
        cdef TTEntry* e = &self._tt[<int>(k & self._tt_mask)]
        return bool(e.used and e.key == k)

    def _tt_get(self, key):
        cdef unsigned long long k = key
        cdef TTEntry* e = &self._tt[<int>(k & self._tt_mask)]
        if not (e.used and e.key == k):
            return None
        return {'depth': e.depth,
                'value': int(e.value) if e.value_is_int else e.value,
                'best_move': (e.sr, e.sc, e.er, e.ec) if e.has_move else None,
                'flag': ('EXACT', 'LOWER', 'UPPER')[e.flag],
                'age': e.age}

    def _tt_keys(self):
        cdef int i
        out = []
        for i in range(self._tt_size):
            if self._tt[i].used:
                out.append(self._tt[i].key)
        return out

    property transposition_table:
        """dict-like 兼容视图；赋值（reset_search 传 {}）即清空数组。"""
        def __get__(self):
            if self._tt_view is None:
                self._tt_view = _TTView(self)
            return self._tt_view
        def __set__(self, value):
            self._tt_clear()

    cdef _store_tt_c(self, object key, int depth, object value, object best_move,
                     object flag) except *:
        """R2: C 级 TT 存储核心（body 与公开 store_tt_entry 逐字一致），
        供 _ab_search 热路径 C 内调用。"""
        cdef unsigned long long k = key
        cdef int idx = <int>(k & self._tt_mask)
        cdef TTEntry* e = &self._tt[idx]
        cdef int fl
        if flag == 'EXACT':
            fl = 0
        elif flag == 'LOWER':
            fl = 1
        else:
            fl = 2
        if e.used and e.depth > depth and e.age >= self.search_generation - 2:
            return
        e.key = k
        e.value = <double>value
        e.value_is_int = 1 if isinstance(value, int) else 0
        e.depth = depth
        e.flag = fl
        e.age = self.search_generation
        e.used = 1
        if best_move is not None:
            if isinstance(best_move, int):
                e.sr = best_move & 15
                e.sc = (best_move >> 4) & 15
                e.er = (best_move >> 8) & 15
                e.ec = (best_move >> 12) & 15
            else:
                e.sr = best_move[0]
                e.sc = best_move[1]
                e.er = best_move[2]
                e.ec = best_move[3]
            e.has_move = 1
        else:
            e.has_move = 0

    def store_tt_entry(self, key, depth, value, best_move, flag='EXACT'):
        """
        M1(D10+A4): TT 定长数组存储。淘汰谓词与原 dict 版逐条一致（同键时）：
        旧条目更深且近两代 => 保留旧条目，否则写入。
        槽位被异键占用（哈希冲突）时同一谓词做深度优先替换；
        命中侧一律完整 key 校验，绝不把异键条目当命中。
        best_move 双格式兼容：A4 打包 int（引擎热路径）与 4-tuple（外部工具直调）。
        R2: body 下沉 _store_tt_c（逐字一致），本方法退化为公开薄包装。
        """
        self._store_tt_c(key, depth, value, best_move, flag)

    cdef _probe_tt_c(self, object key, int depth, double alpha, double beta) except *:
        """R2: C 级 TT 探测核心（恒带窗口），body 与公开 probe_tt 带窗口分支
        逐字一致，供 _ab_search 热路径 C 内调用。"""
        cdef unsigned long long k = key
        cdef int idx = <int>(k & self._tt_mask)
        cdef TTEntry* e = &self._tt[idx]
        cdef double v
        cdef int fl
        cdef object mv
        if e.used and e.key == k:
            mv = (e.sr, e.sc, e.er, e.ec) if e.has_move else None
            if e.depth >= depth:
                v = e.value
                val = int(v) if e.value_is_int else v
                fl = e.flag
                if fl == 0:
                    return val, mv
                if fl == 1 and v >= beta:
                    return val, mv
                if fl == 2 and v <= alpha:
                    return val, mv
                return None, mv
            return None, mv
        return None, None

    def probe_tt(self, key, depth, alpha=None, beta=None):
        """
        M1(D10+A4): TT 定长数组探测。完整 key 校验 + 窗口语义与原版逐条一致。
        best_move 以 4-tuple 返回（与原 dict 版对外形态一致，
        order_moves 入口统一解码回 A4 打包 int）。
        R2: 带窗口分支下沉 _probe_tt_c（逐字一致）；alpha/beta 缺省（外部
        无窗口调用）用极大窗口代理，等价于原「无窗口 => 直接返回 val, mv」。
        """
        if alpha is None or beta is None:
            return self._probe_tt_c(key, depth, 1e300, -1e300)
        return self._probe_tt_c(key, depth, alpha, beta)

    def init_board(self):
        """初始化棋盘"""
        # 新局清理搜索缓存（#4）：同一实例连续多局时，旧局的 TT/killer/history/
        # 位置历史会污染新局搜索。构造期（self.transposition_table 刚建立）也安全。
        if self.clear_tt_on_new_game:
            self.transposition_table.clear()
            self.search_generation = 0
            self._reset_search_state_c()
            self.killer_moves = [[None, None] for _ in range(self.max_ply)]
            self.history_table = {}
            self.position_history = []
            self._pos_count = {}
            self._rep_reset_c()  # R6: C 级判重簿记同点重置
            self.check_history = []
            self.halfmove_clock = 0
            self.halfmove_history = []

        # 红方布局 (0-3行)
        self.board[0] = ['R', 'H', 'B', 'A', 'K', 'A', 'B', 'H', 'R']
        self.board[1] = ['.', '.', '.', '.', '.', '.', '.', '.', '.']
        self.board[2] = ['.', 'C', '.', '.', '.', '.', '.', 'C', '.']
        self.board[3] = ['P', '.', 'P', '.', 'P', '.', 'P', '.', 'P']
        self.board[4] = ['.', '.', '.', '.', '.', '.', '.', '.', '.']

        # 黑方布局 (6-9行)
        self.board[5] = ['.', '.', '.', '.', '.', '.', '.', '.', '.']
        self.board[6] = ['p', '.', 'p', '.', 'p', '.', 'p', '.', 'p']
        self.board[7] = ['.', 'c', '.', '.', '.', '.', '.', 'c', '.']
        self.board[8] = ['.', '.', '.', '.', '.', '.', '.', '.', '.']
        self.board[9] = ['r', 'h', 'b', 'a', 'k', 'a', 'b', 'h', 'r']
        self.recalc_zobrist()

    def display_board(self):
        """显示棋盘：中英文棋子均按固定列宽对齐，高亮用反显不改变宽度"""
        chinese_pieces = {
            'K': '帅', 'A': '仕', 'B': '相', 'R': '车', 'H': '马', 'C': '炮', 'P': '兵',
            'k': '将', 'a': '士', 'b': '象', 'r': '車', 'h': '馬', 'c': '砲', 'p': '卒',
            '.': '·'
        }
        english_pieces = {
            'K': 'K', 'A': 'A', 'B': 'B', 'R': 'R', 'H': 'H', 'C': 'C', 'P': 'P',
            'k': 'k', 'a': 'a', 'b': 'b', 'r': 'r', 'h': 'h', 'c': 'c', 'p': 'p',
            '.': '.'
        }
        piece_map = chinese_pieces if self.display_mode == 'chinese' else english_pieces

        RED = '\033[91m'
        BLACK = '\033[90m'
        HIGHLIGHT = '\033[7m'       # 反显：只改背景，不改变字符列宽
        RESET = '\033[0m'
        use_color = hasattr(sys.stdout, 'isatty') and sys.stdout.isatty()

        CELL = 3
        GRID = '+' + '+'.join('─' * CELL for _ in range(9)) + '+'
        HEAD = '   ' + ''.join(pad_cell(str(j), CELL) for j in range(9))

        print(HEAD)
        print(GRID)
        for i in range(10):
            side = '黑' if i >= 5 else '红'
            side_label = '黑方' if i == 9 else ('红方' if i == 0 else '')
            row_display = []
            for j in range(9):
                piece = self.board[i][j]
                piece_char = piece_map[piece]
                color = ''
                if use_color and piece != '.':
                    color = RED if self.is_red_piece(piece) else BLACK
                is_hl = bool(self.last_move) and (
                    (i, j) == tuple(self.last_move[:2]) or (i, j) == tuple(self.last_move[2:]))
                if is_hl:
                    if use_color:
                        cell = HIGHLIGHT + piece_char + RESET
                    else:
                        cell = '*' + piece_char       # 无颜色环境用 * 标记
                else:
                    cell = color + piece_char + (RESET if color else '')
                row_display.append(pad_cell(cell, CELL))
            print(f"{i} {side}|{''.join(row_display)}| {side_label}")
            if i == 4:  # 楚河汉界
                print('   ' + '─' * (CELL * 9 + 10) + '  楚河  汉界')
        print(GRID)
        print(HEAD)
        print(f"当前回合: {'红方' if self.current_player == 'red' else '黑方'}")
        if self.last_move:
            sr, sc, er, ec = self.last_move
            name = chinese_pieces.get(self.board[er][ec], '未知')
            print(f"上一步移动: ({sr}, {sc}) -> ({er}, {ec}) [{name}]")

    def is_red_piece(self, piece):
        """判断是否为红方棋子"""
        return piece in 'KABRHCP'

    def is_black_piece(self, piece):
        """判断是否为黑方棋子"""
        return piece in 'kabrhcp'

    def count_material(self):
        """统计非将帅子力总数 (用于判断是否进入残局库范围)。P3-A: 读 _cb。"""
        cdef int n = 0, i, j, v
        for i in range(10):
            for j in range(9):
                v = self._cb[i][j]
                if v != 0 and (v if v > 0 else -v) != 1:
                    n += 1
        return n

    cdef int _gen_legal_moves_buf(self, unsigned int* buf, object player) except -1:
        """R1: 全部合法走法核心生成体（缓冲版）。写入调用方提供的 1024 槽缓冲，
        顺序与公开路径逐位一致（同发射序、同合法性过滤），不物化 Python list；
        返回走法数。"""
        cdef int i, k, d, e, nr, nc, t, ro, co
        cdef int sr, sc, er, ec, v, a
        cdef int w, s, ci, n = 0, m2, sidx
        cdef unsigned long long m, b
        cdef unsigned int mv
        cdef bint up, want_red
        # R4: C 级 trial 走法局部量（只碰 _cb/_RO/_CO/将位缓存）
        cdef signed char pv, capc
        cdef int skr, skc, sbr, sbc
        if player is None:
            player = self.current_player
        want_red = (player == 'red')

        # M2b: 只遍历本方棋子位（行主序不变，MOVE_ORDER 逐位一致）。
        ci = 0 if want_red else 1
        for w in range(2):
            m = self._BB[ci][w]
            while m:
                b = m & -m
                s = _ctz64(b) + (w << 6)
                m ^= b
                sr = s // 9
                sc = s - sr * 9
                v = self._cb[sr][sc]
                up = v > 0
                a = v if up else -v

                if a == 1:
                    if up:
                        _gen_steps(self, sr, sc, &_KG_RED[s][0], 4, up, True, buf, &n)
                    else:
                        _gen_steps(self, sr, sc, &_KG_BLK[s][0], 4, up, True, buf, &n)
                elif a == 2:
                    if up:
                        _gen_steps(self, sr, sc, &_AD_RED[s][0], 4, up, False, buf, &n)
                    else:
                        _gen_steps(self, sr, sc, &_AD_BLK[s][0], 4, up, False, buf, &n)
                elif a == 3:
                    for k in range(4):
                        d = _BP_DEST[s][k]
                        if d < 0:
                            continue
                        e = _BP_EYE[s][k]
                        if e >= 0 and self._cb[e // 9][e - (e // 9) * 9] != 0:
                            continue
                        nr = d // 9
                        nc = d - nr * 9
                        if (up and nr >= 5) or ((not up) and nr <= 4):
                            continue
                        t = self._cb[nr][nc]
                        if t != 0 and ((t > 0) == up):
                            continue
                        if n < 1024:
                            buf[n] = sr | (sc << 4) | (nr << 8) | (nc << 12)
                            n += 1
                elif a == 4:
                    ro = self._RO[sr]
                    co = self._CO[sc]
                    _gen_cols(self, sr, sc, _RR[sc][ro], True, up, buf, &n)
                    _gen_rows(self, sr, sc, _RD[sr][co], True, up, buf, &n)
                    _gen_cols(self, sr, sc, _RL[sc][ro], False, up, buf, &n)
                    _gen_rows(self, sr, sc, _RU[sr][co], False, up, buf, &n)
                elif a == 5:
                    for k in range(8):
                        d = _KN_DEST[s][k]
                        if d < 0:
                            continue
                        e = _KN_LEG[s][k]
                        if e >= 0 and self._cb[e // 9][e - (e // 9) * 9] != 0:
                            continue
                        nr = d // 9
                        nc = d - nr * 9
                        t = self._cb[nr][nc]
                        if t != 0 and ((t > 0) == up):
                            continue
                        if n < 1024:
                            buf[n] = sr | (sc << 4) | (nr << 8) | (nc << 12)
                            n += 1
                elif a == 6:
                    ro = self._RO[sr]
                    co = self._CO[sc]
                    _gen_cols(self, sr, sc, _CR[sc][ro], True, up, buf, &n)
                    _gen_rows(self, sr, sc, _CD[sr][co], True, up, buf, &n)
                    _gen_cols(self, sr, sc, _CL[sc][ro], False, up, buf, &n)
                    _gen_rows(self, sr, sc, _CU[sr][co], False, up, buf, &n)
                elif a == 7:
                    if up:
                        _gen_steps(self, sr, sc, &_PW_RED[s][0], 3, up, False, buf, &n)
                    else:
                        _gen_steps(self, sr, sc, &_PW_BLK[s][0], 3, up, False, buf, &n)

        # 合法性过滤（照面/牵制修复，与参考 get_all_legal_moves 同源）：
        #  - 已被将军：逐着 make/check/undo，保留全部应将着法（原逻辑）。
        #  - 未被将军：只有「起点在将的行列或象眼、或终点在将的行列」的着法才可能
        #    把己方将暴露（车/炮牵制、将帅照面、象眼解堵），仅需对这类着法过滤；
        #    其余着法绝不会暴露将，直接保留。原地压缩，顺序与基线逐位一致。
        cdef bint in_chk, sensitive
        cdef int kr, kc
        # R4: C 核 check（等价 is_in_check(player)，去 cpdef str 参数）
        in_chk = self._is_in_check_c(want_red)
        if want_red:
            kr = self._KR
            kc = self._KC
        else:
            kr = self._BR
            kc = self._BC
        m2 = 0
        for i in range(n):
            mv = buf[i]
            sr = mv & 15
            sc = (mv >> 4) & 15
            er = (mv >> 8) & 15
            ec = (mv >> 12) & 15
            sensitive = in_chk or (sr == kr) or (sc == kc) or (er == kr) or (ec == kc)
            if (not sensitive) and (sr == kr - 1 or sr == kr + 1) and (sc == kc - 1 or sc == kc + 1):
                sensitive = True
            if sensitive:
                # R4: C 级 trial 走法——只改写 _attacks_to_c 读取的 4 类状态
                # (_cb/_RO/_CO/将位缓存)，输入子集与 make_move 逐位一致
                # （含吃对方将时清对方将位缓存），替代原 make/check/undo 三连。
                pv = self._cb[sr][sc]
                capc = self._cb[er][ec]
                skr = self._KR; skc = self._KC; sbr = self._BR; sbc = self._BC
                self._cb[er][ec] = pv
                self._cb[sr][sc] = 0
                self._RO[sr] &= ~(1 << sc)
                self._CO[sc] &= ~(1 << sr)
                self._RO[er] |= 1 << ec
                self._CO[ec] |= 1 << er
                if pv == 1:
                    self._KR = er; self._KC = ec
                elif pv == -1:
                    self._BR = er; self._BC = ec
                if capc == 1:
                    self._KR = -1; self._KC = -1
                elif capc == -1:
                    self._BR = -1; self._BC = -1
                if not self._is_in_check_c(want_red):
                    buf[m2] = mv
                    m2 += 1
                self._cb[sr][sc] = pv
                self._cb[er][ec] = capc
                self._RO[sr] |= 1 << sc
                self._CO[sc] |= 1 << sr
                # 终点占位位：被吃子复原后仍占位(保持 set)；空终点才清位（同 undo_move 语义）
                if capc == 0:
                    self._RO[er] &= ~(1 << ec)
                    self._CO[ec] &= ~(1 << er)
                else:
                    self._RO[er] |= 1 << ec
                    self._CO[ec] |= 1 << er
                self._KR = skr; self._KC = skc
                self._BR = sbr; self._BC = sbc
            else:
                buf[m2] = mv
                m2 += 1
        n = m2
        return n

    cpdef _legal_moves_packed(self, player=None):
        """公开列表形式（perft / UI / 根节点）。R1：搜索热路径改走 per-ply
        缓冲（_gen_legal_moves_buf + _sort_moves_buf），不再经此逐节点物化 list。"""
        cdef unsigned int* buf = &self._mvbuf[0]
        cdef int n
        n = self._gen_legal_moves_buf(buf, player)
        return [buf[i] for i in range(n)]

    cdef int _gen_capture_moves_buf(self, unsigned int* buf) except -1:
        """R1: get_capture_moves 的缓冲版（同序、同过滤、不物化 list），
        供 quiescence 热路径使用；返回走法数。"""
        cdef int i, k, d, e, nr, nc, t, ro, co
        cdef int sr, sc, er, ec, v, a
        cdef int w, s, ci, n = 0, m2, sidx
        cdef unsigned long long m, b
        cdef unsigned int mv
        cdef bint up, want_red, sensitive, in_chk
        cdef int kr, kc
        # R4: C 级 trial 走法局部量（只碰 _cb/_RO/_CO/将位缓存）
        cdef signed char pv, capc
        cdef int skr, skc, sbr, sbc
        want_red = (self.current_player == 'red')
        ci = 0 if want_red else 1
        for w in range(2):
            m = self._BB[ci][w]
            while m:
                b = m & -m
                s = _ctz64(b) + (w << 6)
                m ^= b
                sr = s // 9
                sc = s - sr * 9
                v = self._cb[sr][sc]
                up = v > 0
                a = v if up else -v

                if a == 1:
                    if up:
                        _cap_steps_buf(self, sr, sc, &_KG_RED[s][0], 4, up, True, buf, &n)
                    else:
                        _cap_steps_buf(self, sr, sc, &_KG_BLK[s][0], 4, up, True, buf, &n)
                elif a == 2:
                    if up:
                        _cap_steps_buf(self, sr, sc, &_AD_RED[s][0], 4, up, False, buf, &n)
                    else:
                        _cap_steps_buf(self, sr, sc, &_AD_BLK[s][0], 4, up, False, buf, &n)
                elif a == 3:
                    for k in range(4):
                        d = _BP_DEST[s][k]
                        if d < 0:
                            continue
                        e = _BP_EYE[s][k]
                        if e >= 0 and self._cb[e // 9][e - (e // 9) * 9] != 0:
                            continue
                        nr = d // 9
                        nc = d - nr * 9
                        if (up and nr >= 5) or ((not up) and nr <= 4):
                            continue
                        t = self._cb[nr][nc]
                        if t == 0 or ((t > 0) == up):
                            continue
                        if n < 1024:
                            buf[n] = sr | (sc << 4) | (nr << 8) | (nc << 12)
                            n += 1
                elif a == 4:
                    ro = self._RO[sr]
                    co = self._CO[sc]
                    _cap_cols_buf(self, sr, sc, _RR[sc][ro], True, up, buf, &n)
                    _cap_rows_buf(self, sr, sc, _RD[sr][co], True, up, buf, &n)
                    _cap_cols_buf(self, sr, sc, _RL[sc][ro], False, up, buf, &n)
                    _cap_rows_buf(self, sr, sc, _RU[sr][co], False, up, buf, &n)
                elif a == 5:
                    for k in range(8):
                        d = _KN_DEST[s][k]
                        if d < 0:
                            continue
                        e = _KN_LEG[s][k]
                        if e >= 0 and self._cb[e // 9][e - (e // 9) * 9] != 0:
                            continue
                        nr = d // 9
                        nc = d - nr * 9
                        t = self._cb[nr][nc]
                        if t == 0 or ((t > 0) == up):
                            continue
                        if n < 1024:
                            buf[n] = sr | (sc << 4) | (nr << 8) | (nc << 12)
                            n += 1
                elif a == 6:
                    ro = self._RO[sr]
                    co = self._CO[sc]
                    _cap_cols_buf(self, sr, sc, _CR[sc][ro], True, up, buf, &n)
                    _cap_rows_buf(self, sr, sc, _CD[sr][co], True, up, buf, &n)
                    _cap_cols_buf(self, sr, sc, _CL[sc][ro], False, up, buf, &n)
                    _cap_rows_buf(self, sr, sc, _CU[sr][co], False, up, buf, &n)
                elif a == 7:
                    if up:
                        _cap_steps_buf(self, sr, sc, &_PW_RED[s][0], 3, up, False, buf, &n)
                    else:
                        _cap_steps_buf(self, sr, sc, &_PW_BLK[s][0], 3, up, False, buf, &n)

        # 合法性过滤（与 get_capture_moves 同源）：原地压缩，顺序逐位一致。
        # R1: mover 在循环前固定 —— make_move 会把 current_player 翻转到对方，
        # make 后必须检查「走子方」是否被将（与原始 is_in_check(player) 一致），
        # 若误用翻转后的 current_player 会把给出将的合法吃子误删、自困非法吃子误留。
        cdef object mover = self.current_player
        # R4: C 核 check（等价 is_in_check(mover)，去 cpdef str 参数）
        in_chk = self._is_in_check_c(want_red)
        if want_red:
            kr = self._KR
            kc = self._KC
        else:
            kr = self._BR
            kc = self._BC
        m2 = 0
        for i in range(n):
            mv = buf[i]
            sr = mv & 15
            sc = (mv >> 4) & 15
            er = (mv >> 8) & 15
            ec = (mv >> 12) & 15
            sensitive = in_chk or (sr == kr) or (sc == kc) or (er == kr) or (ec == kc)
            if (not sensitive) and (sr == kr - 1 or sr == kr + 1) and (sc == kc - 1 or sc == kc + 1):
                sensitive = True
            if sensitive:
                # R4: C 级 trial 走法（输入子集与 make_move 逐位一致），
                # 替代原 make/check/undo 三连。
                pv = self._cb[sr][sc]
                capc = self._cb[er][ec]
                skr = self._KR; skc = self._KC; sbr = self._BR; sbc = self._BC
                self._cb[er][ec] = pv
                self._cb[sr][sc] = 0
                self._RO[sr] &= ~(1 << sc)
                self._CO[sc] &= ~(1 << sr)
                self._RO[er] |= 1 << ec
                self._CO[ec] |= 1 << er
                if pv == 1:
                    self._KR = er; self._KC = ec
                elif pv == -1:
                    self._BR = er; self._BC = ec
                if capc == 1:
                    self._KR = -1; self._KC = -1
                elif capc == -1:
                    self._BR = -1; self._BC = -1
                if not self._is_in_check_c(want_red):
                    buf[m2] = mv
                    m2 += 1
                self._cb[sr][sc] = pv
                self._cb[er][ec] = capc
                self._RO[sr] |= 1 << sc
                self._CO[sc] |= 1 << sr
                # 终点占位位：被吃子复原后仍占位(保持 set)；空终点才清位（同 undo_move 语义）
                if capc == 0:
                    self._RO[er] &= ~(1 << ec)
                    self._CO[ec] &= ~(1 << er)
                else:
                    self._RO[er] |= 1 << ec
                    self._CO[ec] |= 1 << er
                self._KR = skr; self._KC = skc
                self._BR = sbr; self._BC = sbc
            else:
                buf[m2] = mv
                m2 += 1
        n = m2
        return n

    cdef int _sort_moves_buf(self, unsigned int* buf, int n, int ply_i,
                             object tt_move) except -1:
        """R1: 缓冲 in-place 排序，语义与 order_moves/_score 逐位一致
        （TT 优先、MVV-LVA、killer、history），且与 Python list.sort 一样
        稳定（同分保持生成序）。"""
        cdef int tt = 0
        cdef bint has_tt
        cdef int i, j, sr, sc, er, ec, sv, tv, max_ply
        cdef unsigned int mv
        cdef double score, key_s
        cdef double scores[1024]
        if tt_move is not None:
            if isinstance(tt_move, int):
                tt = tt_move
            else:
                tt = (tt_move[0] | (tt_move[1] << 4) |
                      (tt_move[2] << 8) | (tt_move[3] << 12))
            has_tt = True
        else:
            has_tt = False
        max_ply = self.max_ply
        for i in range(n):
            mv = buf[i]
            if has_tt and mv == tt:
                score = 1000000.0
            else:
                sr = mv & 15
                sc = (mv >> 4) & 15
                er = (mv >> 8) & 15
                ec = (mv >> 12) & 15
                sv = self._cb[sr][sc]
                tv = self._cb[er][ec]
                if sv < 0:
                    sv = -sv
                if tv < 0:
                    tv = -tv
                if tv != 0:
                    score = 10000.0 + _PV[tv] - _PV[sv] / 100.0
                else:
                    score = 0.0
                    # R5: C 数组读（killer 0=none；history int64 与旧 dict 版同算术）
                    if ply_i < max_ply:
                        if mv == self._km[2 * ply_i]:
                            score += 9000.0
                        elif mv == self._km[2 * ply_i + 1]:
                            score += 8000.0
                    if mv < 65536:
                        score += self._hist[mv]
            scores[i] = score
        # 稳定插入排序（降序；同分不交换 => 与 list.sort(reverse=True) 同序）
        for i in range(1, n):
            key_s = scores[i]
            mv = buf[i]
            j = i - 1
            while j >= 0 and scores[j] < key_s:
                scores[j + 1] = scores[j]
                buf[j + 1] = buf[j]
                j -= 1
            scores[j + 1] = key_s
            buf[j + 1] = mv
        return 0

    cpdef get_all_legal_moves(self, player=None):
        """公开 API：返回 (sr,sc,er,ec) 元组列表（顺序=内部打包生成序，逐位不变）。
        A4: 内部热路径走 _legal_moves_packed 打包编码，仅此边界解包回元组。
        不含长将"禁招"过滤——与 py/cy 口径一致，禁招在决策点（AI 根 /
        make_human_move）单独施加，避免污染 perft/调试用的原始合法走法。"""
        packed = self._legal_moves_packed(player)
        return [_mv2t(m) for m in packed]

    cpdef attacks_to(self, row, col, player):
        """R4: 公开薄包装 → cdef 类型化核 _attacks_to_c（body 逐字一致）。"""
        return self._attacks_to_c(row, col, (player == 'red'))

    cdef bint _attacks_to_c(self, int rr, int cc, bint want_red) except 2:
        """判断 (rr,cc) 是否被 want_red 的对方攻击（A3 反向探测版，R4 C 核）。

        与旧 is_under_attack（全盘 get_piece_moves 生成再查目标格）逐格等价，
        含两个 quirk（tools/_diag_bitboard.py:147-162）：
        (a) 照面特例：把 (row,col) 直接当作 player 将位，不管该格实际棋子；
            攻击方王同列且中间无子即 True（目标格是对方王格也判成立）。
        (b) 照面检查之后：目标格是攻击方自己的棋子 => 不算被攻击。
        反向探测：4 射线查车/炮（第一/二子 blocker 计数）、8 马腿位查马、
        4 象眼查象（象不过河按目标半场判定）、兵攻击格常数表、仕/将宫内步源；
        将步沿用 kings_face_each_other_after_move 过滤（与 get_king_moves 同款）。
        """
        cdef int i, j, r, start_row, end_row, v, v2
        cdef int ro = 0, co = 0, msk, bb, ii, jj, sidx
        cdef int kr, kc, k, sr, sc, lr, lc, dr, dc, tgt
        cdef bint has_piece_between, found
        cdef signed char enemy_king_code
        cdef signed char att_advisor, att_bishop, att_rook, att_knight
        cdef signed char att_cannon, att_pawn
        cdef int drs4[4]
        cdef int dcs4[4]
        cdef int drs8[8]
        cdef int dcs8[8]
        cdef int ldr8[8]
        cdef int ldc8[8]
        cdef int bdrs[4]
        cdef int bdcs[4]
        cdef int adrs[4]
        cdef int adcs[4]
        cdef int kdrs[4]
        cdef int kdcs[4]

        # 攻击方 = player 的对方；编码 K=1 A=2 B=3 R=4 H=5 C=6 P=7（红正黑负）
        enemy_king_code = -1 if want_red else 1  # 红帅找黑将(-1)，黑将找红帅(+1)
        att_advisor = -2 if want_red else 2
        att_bishop = -3 if want_red else 3
        att_rook = -4 if want_red else 4
        att_knight = -5 if want_red else 5
        att_cannon = -6 if want_red else 6
        att_pawn = -7 if want_red else 7

        # ── quirk (a) 照面：M2b 用缓存的攻击方将位，(rr,cc) 当 player 将位 ──
        if enemy_king_code == -1:
            kr = self._BR; kc = self._BC
        else:
            kr = self._KR; kc = self._KC
        if kr >= 0 and cc == kc:
            start_row = min(rr, kr) + 1
            end_row = max(rr, kr)
            has_piece_between = False
            for r in range(start_row, end_row):
                if (self._CO[cc] >> r) & 1:
                    has_piece_between = True
                    break
            if not has_piece_between:
                return True

        # ── quirk (b) 目标格是攻击方自己的棋子 => 不算被攻击 ──
        tgt = self._cb[rr][cc]
        if tgt != 0 and ((want_red and tgt < 0) or ((not want_red) and tgt > 0)):
            return False

        # ── M2a 4 射线查表：车=沿线第一子；炮=T空时第一子(滑行可达)/T有子时第二子 ──
        # 目标格自身从 occupancy 中剔除，与 m1 从 (rr+dr,cc+dc) 起扫的语义一致。
        ro = self._RO[rr] & ~(1 << cc)
        co = self._CO[cc] & ~(1 << rr)
        sidx = rr * 9 + cc

        msk = _RR[cc][ro]              # 右：首子=最高位
        if msk:
            jj = _HIGH_OF[msk]
            if (ro >> jj) & 1:
                v = self._cb[rr][jj]
                if v == att_rook:
                    return True
                if v == att_cannon and tgt == 0:
                    return True
        msk = _CR[cc][ro]              # 右：炮架后首子=最高位
        if msk and tgt != 0 and self._cb[rr][_HIGH_OF[msk]] == att_cannon:
            return True
        msk = _RD[rr][co]              # 下：首子=最高位
        if msk:
            ii = _HIGH_OF[msk]
            if (co >> ii) & 1:
                v = self._cb[ii][cc]
                if v == att_rook:
                    return True
                if v == att_cannon and tgt == 0:
                    return True
        msk = _CD[rr][co]
        if msk and tgt != 0 and self._cb[_HIGH_OF[msk]][cc] == att_cannon:
            return True
        msk = _RL[cc][ro]              # 左：首子=最低位
        if msk:
            bb = msk & -msk
            jj = _BIT_OF[bb]
            if (ro >> jj) & 1:
                v = self._cb[rr][jj]
                if v == att_rook:
                    return True
                if v == att_cannon and tgt == 0:
                    return True
        msk = _CL[cc][ro]
        if msk and tgt != 0 and self._cb[rr][_BIT_OF[msk & -msk]] == att_cannon:
            return True
        msk = _RU[rr][co]              # 上：首子=最低位
        if msk:
            bb = msk & -msk
            ii = _BIT_OF[bb]
            if (co >> ii) & 1:
                v = self._cb[ii][cc]
                if v == att_rook:
                    return True
                if v == att_cannon and tgt == 0:
                    return True
        msk = _CU[rr][co]
        if msk and tgt != 0 and self._cb[_BIT_OF[msk & -msk]][cc] == att_cannon:
            return True

        # ── M2a 马反向查表：源 = 目标-步幅，腿 = 源+腿偏移（预生成）──
        for k in range(8):
            sr = _KN_SRC[sidx][k]
            if sr < 0:
                continue
            ii = sr // 9
            if self._cb[ii][sr - ii * 9] != att_knight:
                continue
            lr = _KN_SLEG[sidx][k]
            if lr >= 0:
                ii = lr // 9
                if self._cb[ii][lr - ii * 9] != 0:
                    continue
            return True

        # ── 4 象眼查象：源 = 目标-(dr,dc)，象眼 = 源+(dr/2,dc/2)（须空）。
        #    象不过河按目标半场判定（get_bishop_moves：红象目标 nr>=5 丢弃、黑象 nr<=4 丢弃）
        #    => 攻击方是黑象(want_red)只可能攻击 rr>=5，红象只可能攻击 rr<=4。──
        if (want_red and rr >= 5) or ((not want_red) and rr <= 4):
            for k in range(4):
                sr = _BP_SRC[sidx][k]
                if sr < 0:
                    continue
                ii = sr // 9
                if self._cb[ii][sr - ii * 9] != att_bishop:
                    continue
                lr = _BP_SLEG[sidx][k]
                if lr >= 0:
                    ii = lr // 9
                    if self._cb[ii][lr - ii * 9] != 0:
                        continue
                return True

        # ── 兵攻击格常数表：红兵前进源 = 目标-(1,0) 恒查；横移源 = 同行左右，
        #    仅当源行已过河（get_pawn_moves 按源行 r>=5 / r<=4 判定，横移源行=目标行）。
        #    黑卒方向 (-1,0)=向上（黑卒 (5,3) 攻击 (4,3)）。──
        if want_red:
            # 攻击方是黑卒
            sr = rr + 1
            if sr < 10 and self._cb[sr][cc] == att_pawn:
                return True
            if rr <= 4:
                if cc - 1 >= 0 and self._cb[rr][cc - 1] == att_pawn:
                    return True
                if cc + 1 < 9 and self._cb[rr][cc + 1] == att_pawn:
                    return True
        else:
            # 攻击方是红兵
            sr = rr - 1
            if 0 <= sr < 10 and self._cb[sr][cc] == att_pawn:
                return True
            if rr >= 5:
                if cc - 1 >= 0 and self._cb[rr][cc - 1] == att_pawn:
                    return True
                if cc + 1 < 9 and self._cb[rr][cc + 1] == att_pawn:
                    return True

        # ── 仕/将宫内步源：目标必须在攻击方九宫（get_advisor_moves/get_king_moves
        #    均按目标宫内判定：红宫 0-2 行 3-5 列、黑宫 7-9 行 3-5 列）；
        #    将步再过 kings_face_each_other_after_move 过滤（get_king_moves 同款）。──
        if (want_red and 7 <= rr <= 9 and 3 <= cc <= 5) or \
           ((not want_red) and 0 <= rr <= 2 and 3 <= cc <= 5):
            adrs[0]=-1; adrs[1]=-1; adrs[2]=1; adrs[3]=1
            adcs[0]=-1; adcs[1]=1; adcs[2]=-1; adcs[3]=1
            for k in range(4):
                sr = rr - adrs[k]
                sc = cc - adcs[k]
                if 0 <= sr < 10 and 0 <= sc < 9 and self._cb[sr][sc] == att_advisor:
                    return True
            kdrs[0]=0; kdrs[1]=1; kdrs[2]=0; kdrs[3]=-1
            kdcs[0]=1; kdcs[1]=0; kdcs[2]=-1; kdcs[3]=0
            for k in range(4):
                sr = rr - kdrs[k]
                sc = cc - kdcs[k]
                if not (0 <= sr < 10 and 0 <= sc < 9):
                    continue
                if self._cb[sr][sc] != enemy_king_code:
                    continue
                if self.kings_face_each_other_after_move(sr, sc, rr, cc):
                    continue
                return True
        return False

    cpdef is_under_attack(self, row, col, player):
        """旧名保留：A3 起为 attacks_to 的薄封装（语义逐格不变）。"""
        return self.attacks_to(row, col, player)

    cpdef is_defended(self, row, col, player):
        """判断位置(row, col)是否被己方棋子保护。P3-A: 读 _cb。"""
        cdef int rr = row, cc = col
        cdef int i, j, v
        cdef bint want_red = (player == 'red')
        # 检查己方其他棋子是否能移动到这个位置（保护它）
        for i in range(10):
            for j in range(9):
                v = self._cb[i][j]
                if v != 0 and ((want_red and v > 0) or ((not want_red) and v < 0)):
                    moves = self.get_piece_moves(i, j)
                    for move in moves:
                        if ((move >> 8) & 15) == rr and ((move >> 12) & 15) == cc:
                            return True
        return False

    cpdef is_in_check(self, player):
        """判断玩家player是否被将军。M2b: 缓存将位 O(1)。"""
        cdef signed char king_code = 1 if player == 'red' else -1
        cdef int kr, kc
        if king_code == 1:
            kr = self._KR; kc = self._KC
        else:
            kr = self._BR; kc = self._BC
        if kr < 0:
            return False
        return self.is_under_attack(kr, kc, player)

    cdef bint _is_in_check_c(self, bint want_red) except 2:
        """R4: is_in_check 的 C 核（缓存将位 + 反向探测），语义与公开 is_in_check 相同。"""
        cdef int kr, kc
        if want_red:
            kr = self._KR; kc = self._KC
        else:
            kr = self._BR; kc = self._BC
        if kr < 0:
            return False
        return self._attacks_to_c(kr, kc, want_red)

    cpdef get_piece_moves(self, row, col):
        """获取单个棋子的所有合法走法。P3-A: 读 _cb 整数编码。"""
        cdef int r = row, c = col
        cdef int a = self._cb[r][c]
        if a < 0: a = -a  # abs(编码)：K=1 A=2 B=3 R=4 H=5 C=6 P=7
        moves = []

        if a == 1:  # 将/帅
            moves = self.get_king_moves(r, c)
        elif a == 2:  # 仕/士
            moves = self.get_advisor_moves(r, c)
        elif a == 3:  # 相/象
            moves = self.get_bishop_moves(r, c)
        elif a == 4:  # 车
            moves = self.get_rook_moves(r, c)
        elif a == 5:  # 马
            moves = self.get_knight_moves(r, c)
        elif a == 6:  # 炮
            moves = self.get_cannon_moves(r, c)
        elif a == 7:  # 兵/卒
            moves = self.get_pawn_moves(r, c)

        return moves

    cpdef get_king_moves(self, row, col):
        """M2a 表驱动：目标格按九宫预生成，顺序与 m1 完全一致。"""
        cdef int r = row, c = col, s = r * 9 + c
        cdef bint up = self._cb[r][c] > 0
        cdef list moves = []
        if up:
            _emit_steps(self, r, c, &_KG_RED[s][0], 4, up, True, moves)
        else:
            _emit_steps(self, r, c, &_KG_BLK[s][0], 4, up, True, moves)
        return moves

    cpdef get_advisor_moves(self, row, col):
        """M2a 表驱动：仕/士宫内步目标预生成。"""
        cdef int r = row, c = col, s = r * 9 + c
        cdef bint up = self._cb[r][c] > 0
        cdef list moves = []
        if up:
            _emit_steps(self, r, c, &_AD_RED[s][0], 4, up, False, moves)
        else:
            _emit_steps(self, r, c, &_AD_BLK[s][0], 4, up, False, moves)
        return moves

    cpdef get_bishop_moves(self, row, col):
        """M2a 表驱动：象眼/目标格预生成，过河判定保留。"""
        cdef int r = row, c = col, s = r * 9 + c
        cdef int k, d, e, nr, nc, t
        cdef bint up = self._cb[r][c] > 0
        cdef list moves = []
        for k in range(4):
            d = _BP_DEST[s][k]
            if d < 0:
                continue
            e = _BP_EYE[s][k]
            if e >= 0 and self._cb[e // 9][e - (e // 9) * 9] != 0:
                continue
            nr = d // 9
            nc = d - nr * 9
            if (up and nr >= 5) or ((not up) and nr <= 4):
                continue
            t = self._cb[nr][nc]
            if t != 0 and ((t > 0) == up):
                continue
            moves.append(r | (c << 4) | (nr << 8) | (nc << 12))
        return moves

    cpdef get_rook_moves(self, row, col):
        """M2a 表驱动：车按行/列 occupancy O(1) 查表，方向顺序与 m1 逐位一致。"""
        cdef int r = row, c = col
        cdef bint up = self._cb[r][c] > 0
        cdef list moves = []
        cdef int ro = self._RO[r], co = self._CO[c]
        _emit_cols(self, r, c, _RR[c][ro], True, up, moves)
        _emit_rows(self, r, c, _RD[r][co], True, up, moves)
        _emit_cols(self, r, c, _RL[c][ro], False, up, moves)
        _emit_rows(self, r, c, _RU[r][co], False, up, moves)
        return moves

    cpdef get_knight_moves(self, row, col):
        """M2a 表驱动：马腿位与目标格预生成，方向顺序与 m1 完全一致。"""
        cdef int r = row, c = col, s = r * 9 + c
        cdef int k, d, l, nr, nc, t
        cdef bint up = self._cb[r][c] > 0
        cdef list moves = []
        for k in range(8):
            d = _KN_DEST[s][k]
            if d < 0:
                continue
            l = _KN_LEG[s][k]
            if l >= 0 and self._cb[l // 9][l - (l // 9) * 9] != 0:
                continue
            nr = d // 9
            nc = d - nr * 9
            t = self._cb[nr][nc]
            if t != 0 and ((t > 0) == up):
                continue
            moves.append(r | (c << 4) | (nr << 8) | (nc << 12))
        return moves

    cpdef get_cannon_moves(self, row, col):
        """M2a 表驱动：炮按行/列 occupancy 查表（含炮架后的第一子），顺序一致。"""
        cdef int r = row, c = col
        cdef bint up = self._cb[r][c] > 0
        cdef list moves = []
        cdef int ro = self._RO[r], co = self._CO[c]
        _emit_cols(self, r, c, _CR[c][ro], True, up, moves)
        _emit_rows(self, r, c, _CD[r][co], True, up, moves)
        _emit_cols(self, r, c, _CL[c][ro], False, up, moves)
        _emit_rows(self, r, c, _CU[r][co], False, up, moves)
        return moves

    cpdef get_pawn_moves(self, row, col):
        """M2a 表驱动：兵/卒目标格预生成（含过河横移门控）。"""
        cdef int r = row, c = col, s = r * 9 + c
        cdef bint up = self._cb[r][c] > 0
        cdef list moves = []
        if up:
            _emit_steps(self, r, c, &_PW_RED[s][0], 3, up, False, moves)
        else:
            _emit_steps(self, r, c, &_PW_BLK[s][0], 3, up, False, moves)
        return moves

    def is_valid_move(self, start_row, start_col, end_row, end_col):
        """验证走法是否基本合法。P3-A: 读 _cb。"""
        cdef int sr = start_row, sc = start_col, er = end_row, ec = end_col
        cdef int sv, ev
        # 检查是否在棋盘内
        if not (0 <= er < 10 and 0 <= ec < 9):
            return False

        sv = self._cb[sr][sc]
        ev = self._cb[er][ec]

        # 不能吃自己的棋子
        if (sv > 0 and ev > 0) or (sv < 0 and ev < 0):
            return False

        return True

    cpdef kings_face_each_other_after_move(self, start_row, start_col, end_row, end_col):
        """M2b: 用缓存将位 + 列 occupancy 判照面，无 90 格扫描 / 无 _cb 临时改写。"""
        cdef int sr = start_row, sc = start_col, er = end_row, ec = end_col
        cdef int r, col, lo, hi, co
        cdef signed char mv = self._cb[sr][sc]
        cdef int kr = self._KR, kc = self._KC, br = self._BR, bc = self._BC
        cdef bint blocked = False
        if mv == 1:
            kr = er; kc = ec
        elif mv == -1:
            br = er; bc = ec
        if kr < 0 or br < 0 or kc != bc:
            return False
        col = kc
        co = self._CO[col]
        if sc == col:
            co &= ~(1 << sr)
        if ec == col:
            co |= 1 << er
        lo = min(kr, br) + 1
        hi = max(kr, br)
        for r in range(lo, hi):
            if (co >> r) & 1:
                blocked = True
                break
        return not blocked

    cdef double _ab_search(self, int depth, double alpha, double beta, bint maximizing,
                           double start_time, int ply, bint allow_null, int extensions) except *:
        """R2: C 级 alpha-beta 核心（类型化局部量，递归留在 C 内），
        语义与公开 alpha_beta_search 逐字一致（分数用 double：Python int
        在 2^53 内与 double 精确互转，IEEE 运算位一致，搜索树不变）。"""
        self.nodes_searched += 1

        # 保存入口窗口, 供 TT flag 判定 (循环中的 alpha/beta 会被更新, 不能用于判定)
        cdef double alpha_orig = alpha, beta_orig = beta
        cdef double null_alpha, null_beta, null_score, a0, b0
        cdef int R
        cdef object flag

        # 最大延伸深度限制（防止无限延伸）
        cdef int max_extensions = 16

        # 时间检查（遵守自适应时间预算；stop_requested 供 UCI stop 中断）
        cdef double limit
        limit = <double>(self._effective_time_limit or self.thinking_time)
        if self.stop_requested or _time() - start_time > limit:
            return self._eval_board_c()

        # 检查置换表（R2: C 级探测，恒带窗口）
        # R6: 内联 get_zobrist_key（属性读，语义一致）
        cdef object zobrist_key = self._zobrist_key
        cdef object tt_value, tt_move
        tt_value, tt_move = self._probe_tt_c(zobrist_key, depth, alpha, beta)
        if self.use_cache and tt_value is not None:
            return tt_value

        # 检查重复局面（和棋）R6: C 级哈希表（count 语义与 _pos_count 严格一致）
        if self._rep_get_c(self._zkey_c) >= 2:
            return 0  # 重复局面判和

        # 叶子节点 - 使用quiescence搜索（沿用当前节点的极大/极小方）
        # 传入绝对 ply 供将死分数口径统一（#3）
        if depth == 0:
            return self._q_search(alpha, beta, 0, start_time, maximizing, ply)

        # Null Move Pruning - 在非PV节点且不在将军状态下尝试
        # 只在深度足够且允许null move时使用
        if allow_null and depth >= 3 and not self._is_in_check_c(self.current_player == 'red'):
            # 执行null move（切换玩家但不移动棋子）
            self.current_player = 'black' if self.current_player == 'red' else 'red'
            self._zobrist_key ^= self.ZOBRIST_SIDE  # 走子方是 Zobrist 的一部分
            self._zkey_c ^= <unsigned long long>self.ZOBRIST_SIDE  # R6: 同步 C 侧

            # 使用减少的深度搜索（R=2）
            # 注意：本引擎用绝对分数（红正黑负），不能用 negamax 的 -score/-beta。
            # 零窗口须按节点类型对称：极大方检验"能否>=beta"→(beta-1,beta)；
            # 极小方检验"能否<=alpha"→(alpha,alpha+1)。旧代码极小方也用(beta-1,beta)
            # 却按 <=alpha 裁剪，窗口与判据错配，极小方裁剪基本失效（#1）。
            R = 2
            if self.fix_nmp_min_window and not maximizing:
                null_alpha = alpha
                null_beta = alpha + 1
            else:
                null_alpha = beta - 1
                null_beta = beta
            null_score = self._ab_search(
                depth - R - 1,
                null_alpha,
                null_beta,
                not maximizing,
                start_time,
                ply + 1,
                0,  # 不允许连续null move
                extensions  # 传递当前延伸深度
            )

            # 撤销null move
            self.current_player = 'black' if self.current_player == 'red' else 'red'
            self._zobrist_key ^= self.ZOBRIST_SIDE
            self._zkey_c ^= <unsigned long long>self.ZOBRIST_SIDE  # R6: 同步 C 侧

            # 绝对分数下，极大方用 >=beta，极小方用 <=alpha 对称处理
            if maximizing and null_score >= beta:
                return beta
            elif (not maximizing) and null_score <= alpha:
                return alpha

        # 无合法走法 = 当前走子方被将死/困毙 (中国象棋困毙亦判负)。
        # 只需一次走法生成: 旧实现先 is_checkmate('red')+('black') 各生成一次,
        # 再 get_all_legal_moves() 又生成一次, 每节点 3 次全量生成, 是最大浪费。
        # R1: per-ply 缓冲 — 走法表存 _mvbufs[ply]，在更深递归期间存活，
        # 不再逐节点物化 Python list；ply >= 64 时防御性回退旧 list 路径。
        cdef bint r1use = ply < 64
        cdef unsigned int* r1buf = NULL
        cdef list r1list = None
        cdef int n_moves
        if r1use:
            r1buf = &self._mvbufs[ply][0]
            n_moves = self._gen_legal_moves_buf(r1buf, None)
            if n_moves:
                # 走法排序（传递ply用于killer moves，传递tt_move优先考虑）
                self._sort_moves_buf(r1buf, n_moves, ply, tt_move)
        else:
            r1list = self._legal_moves_packed()
            if r1list:
                r1list = self.order_moves(r1list, ply, tt_move)
            n_moves = len(r1list)
        if n_moves == 0:
            if self.use_mate_score:
                # ±(MATE-ply): 近的杀棋分数更高, 引擎才会主动找最快将死
                mated_by_red = (self.current_player == 'red')
                return (-self.MATE_VALUE + ply) if mated_by_red else (self.MATE_VALUE - ply)
            return self._eval_board_c()

        # R2: 类型化局部量（score/depth 用 double/int，move 用 unsigned int）
        cdef int i, mv, start_row, start_col, end_row, end_col
        cdef signed char capc  # R5: C make/undo 的被吃子 code（0='.'）
        cdef double eval_score, base_depth, max_eval, min_eval
        cdef bint first_move, gives_check, use_extension, use_lmr
        cdef int new_extensions, Rl, base_depth_i
        cdef unsigned int best_move_this_node
        cdef bint have_best

        if maximizing:
            max_eval = -1e308  # 原 float('-inf')；score 量级 <=1e5，比较语义一致
            first_move = 1
            have_best = 0

            for i in range(n_moves):
                mv = r1buf[i] if r1use else r1list[i]
                start_row = mv & 15
                start_col = (mv >> 4) & 15
                end_row = (mv >> 8) & 15
                end_col = (mv >> 12) & 15
                capc = self._make_move_c(start_row, start_col, end_row, end_col)

                # Check Extension: 检查这步棋是否将军对方（R4: C 核，等价 is_in_check('black')）
                gives_check = self._is_in_check_c(0)

                # 确定搜索深度（考虑将军延伸）
                if gives_check and extensions < max_extensions:
                    base_depth_i = depth  # 将军延伸：不减少深度
                    use_extension = 1
                    new_extensions = extensions + 1
                else:
                    base_depth_i = depth - 1  # 正常深度
                    use_extension = 0
                    new_extensions = extensions

                # Late Move Reductions (不在延伸时使用)
                use_lmr = (
                    not use_extension and  # 延伸时不使用LMR
                    i >= 4
                    and depth >= 3
                    and capc == 0
                    and not gives_check
                )

                # Principal Variation Search (PVS) + LMR + Check Extensions
                if first_move:
                    eval_score = self._ab_search(base_depth_i, alpha, beta, 0, start_time, ply + 1, 1, new_extensions)
                    first_move = 0
                else:
                    if use_lmr:
                        Rl = 1 if depth < 6 else 2
                        eval_score = self._ab_search(base_depth_i - Rl, alpha, alpha + 1, 0, start_time, ply + 1, 1, new_extensions)
                        if alpha < eval_score < beta:
                            eval_score = self._ab_search(base_depth_i, alpha, alpha + 1, 0, start_time, ply + 1, 1, new_extensions)
                        if alpha < eval_score < beta:
                            eval_score = self._ab_search(base_depth_i, alpha, beta, 0, start_time, ply + 1, 1, new_extensions)
                    else:
                        eval_score = self._ab_search(base_depth_i, alpha, alpha + 1, 0, start_time, ply + 1, 1, new_extensions)
                        if alpha < eval_score < beta:
                            eval_score = self._ab_search(base_depth_i, alpha, beta, 0, start_time, ply + 1, 1, new_extensions)

                self._undo_move_c(start_row, start_col, end_row, end_col, capc)

                if eval_score > max_eval:
                    max_eval = eval_score
                    best_move_this_node = mv
                    have_best = 1

                if eval_score > alpha:
                    alpha = eval_score
                    self.update_history(mv, depth)

                if beta <= alpha:
                    self.update_killer_moves(mv, ply)
                    break

            if self.use_cache and have_best:
                if self.use_tt_flag_fix:
                    a0 = alpha_orig
                    b0 = beta_orig
                else:
                    a0 = alpha
                    b0 = beta
                flag = 'LOWER' if max_eval >= b0 else ('UPPER' if max_eval <= a0 else 'EXACT')
                self._store_tt_c(zobrist_key, depth, max_eval, best_move_this_node, flag)
            return max_eval
        else:
            min_eval = 1e308  # 原 float('inf')
            first_move = 1
            have_best = 0

            for i in range(n_moves):
                mv = r1buf[i] if r1use else r1list[i]
                start_row = mv & 15
                start_col = (mv >> 4) & 15
                end_row = (mv >> 8) & 15
                end_col = (mv >> 12) & 15
                capc = self._make_move_c(start_row, start_col, end_row, end_col)

                # Check Extension: 检查这步棋是否将军对方（R4: C 核，等价 is_in_check('red')）
                gives_check = self._is_in_check_c(1)

                # 确定搜索深度（考虑将军延伸）
                if gives_check and extensions < max_extensions:
                    base_depth_i = depth  # 将军延伸：不减少深度
                    use_extension = 1
                    new_extensions = extensions + 1
                else:
                    base_depth_i = depth - 1  # 正常深度
                    use_extension = 0
                    new_extensions = extensions

                # Late Move Reductions (不在延伸时使用)
                use_lmr = (
                    not use_extension and  # 延伸时不使用LMR
                    i >= 4
                    and depth >= 3
                    and capc == 0
                    and not gives_check
                )

                # Principal Variation Search (PVS) + LMR + Check Extensions
                if first_move:
                    eval_score = self._ab_search(base_depth_i, alpha, beta, 1, start_time, ply + 1, 1, new_extensions)
                    first_move = 0
                else:
                    if use_lmr:
                        Rl = 1 if depth < 6 else 2
                        eval_score = self._ab_search(base_depth_i - Rl, beta - 1, beta, 1, start_time, ply + 1, 1, new_extensions)
                        if alpha < eval_score < beta:
                            eval_score = self._ab_search(base_depth_i, beta - 1, beta, 1, start_time, ply + 1, 1, new_extensions)
                        if alpha < eval_score < beta:
                            eval_score = self._ab_search(base_depth_i, alpha, beta, 1, start_time, ply + 1, 1, new_extensions)
                    else:
                        eval_score = self._ab_search(base_depth_i, beta - 1, beta, 1, start_time, ply + 1, 1, new_extensions)
                        if alpha < eval_score < beta:
                            eval_score = self._ab_search(base_depth_i, alpha, beta, 1, start_time, ply + 1, 1, new_extensions)

                self._undo_move_c(start_row, start_col, end_row, end_col, capc)

                if eval_score < min_eval:
                    min_eval = eval_score
                    best_move_this_node = mv
                    have_best = 1

                if eval_score < beta:
                    beta = eval_score
                    self.update_history(mv, depth)

                if beta <= alpha:
                    self.update_killer_moves(mv, ply)
                    break

            if self.use_cache and have_best:
                if self.use_tt_flag_fix:
                    a0 = alpha_orig
                    b0 = beta_orig
                else:
                    a0 = alpha
                    b0 = beta
                flag = 'UPPER' if min_eval <= a0 else ('LOWER' if min_eval >= b0 else 'EXACT')
                self._store_tt_c(zobrist_key, depth, min_eval, best_move_this_node, flag)
            return min_eval

    def alpha_beta_search(self, depth, alpha, beta, maximizing_player, start_time, ply=0, allow_null_move=True, extensions=0):
        """Alpha-Beta搜索算法（带Quiescence搜索、Null move pruning、PVS和检查延伸）。
        R2: 公开薄包装；热路径递归走 C 级 _ab_search。"""
        return self._ab_search(depth, alpha, beta, maximizing_player, start_time,
                               ply, allow_null_move, extensions)

    def get_adaptive_thinking_time(self):
        """智能时间管理 - 根据局面复杂度调整思考时间"""
        base_time = self.thinking_time

        # 1. 统计棋盘上的棋子数量（判断游戏阶段）
        piece_count = sum(1 for row in self.board for piece in row if piece != '.')

        # 2. 统计合法走法数量（判断局面复杂度）
        legal_moves = len(self.get_all_legal_moves())

        # 3. 初始化时间倍数
        time_multiplier = 1.0

        # 4. 根据游戏阶段调整
        if piece_count > 20:
            # 开局阶段 - 减少思考时间（有开局库支持）
            time_multiplier *= 0.7
        elif piece_count > 10:
            # 中局阶段 - 增加思考时间（最复杂）
            time_multiplier *= 1.3
        else:
            # 残局阶段 - 正常时间
            time_multiplier *= 1.0

        # 5. 根据走法数量调整（局面复杂度）
        if legal_moves > 45:
            # 走法很多，局面复杂
            time_multiplier *= 1.3
        elif legal_moves > 35:
            # 走法较多
            time_multiplier *= 1.1
        elif legal_moves < 20:
            # 走法较少，局面简单
            time_multiplier *= 0.8
        elif legal_moves < 10:
            # 走法很少
            time_multiplier *= 0.6

        # 6. 如果被将军，增加思考时间（关键局面）
        if self._is_in_check_c(self.current_player == 'red'):
            time_multiplier *= 1.5

        # 7. 如果在开局库范围内，大幅减少时间
        if len(self.move_history) < 10:
            time_multiplier *= 0.5

        # 8. 应用倍数并设置上下界
        if self.use_full_time_budget:
            # 职业开局库覆盖前 24 手, 开局阶段多数根本不搜索;
            # 旧逻辑的"开局减时"和"前10手减半"恰好砸在脱库后最需要思考的中局。
            # 改为以用户设定时间为准, 只按复杂度在 [0.8, 1.5] 倍内微调。
            adjusted_time = base_time
            if legal_moves > 45:
                adjusted_time *= 1.2
            elif legal_moves < 12:
                adjusted_time *= 0.8
            if self._is_in_check_c(self.current_player == 'red'):
                adjusted_time *= 1.25
            min_time = base_time * 0.8
            max_time = base_time * 1.5
        else:
            adjusted_time = base_time * time_multiplier
            min_time = base_time * 0.3
            max_time = base_time * 2.0

        final_time = max(min_time, min(adjusted_time, max_time))

        return final_time

    def iterative_deepening_search(self):
        """迭代加深搜索（开局库 + 智能时间管理）。多进程路径已移除（实测更慢且结果不一致）。

        注意：stop_requested 不在此重置（会与 UCI 的 go/stop 竞争），
        由调用方（uci_interface / 服务端）在发起搜索前自行清除。
        """

        try:
            # 1) 职业开局库优先 (51,101 局面, 最深 23 手; 只取合法着法)
            if self.use_pro_book and self.pro_book and len(self.move_history) < 24:
                legal = self.get_all_legal_moves()
                move, info = self.pro_book.pick_book_move(self.move_history, legal)
                if move:
                    self.last_search_stats = {'source': 'pro_book', 'time': 0.0, 'nodes': 0,
                                              'depth': 0, 'nps': 0, 'info': info}
                    print(f"[pro_book] 使用职业开局库: {info}")
                    return move

            # 2) 手写开局库兜底 (仅前 10 手)
            if self.use_opening_book and self.opening_book and len(self.move_history) < 10:
                book_move = self.opening_book.get_book_move_by_moves(self.move_history)
                if book_move:
                    self.last_search_stats = {'source': 'opening_book', 'time': 0.0, 'nodes': 0,
                                              'depth': 0, 'nps': 0, 'info': str(book_move)}
                    print(f"📚 使用开局库走法: {book_move}")
                    return book_move

            # 3) 残局库 (子力 <= 阈值时查询 CDB, 带缓存/超时降级)
            if self.use_endgame_book and self.endgame_book and \
                    self.count_material() <= self.egtb_piece_limit:
                eg_move, src = self.endgame_book.probe(
                    self.board, self.current_player, self.get_all_legal_moves())
                if eg_move:
                    self.last_search_stats = {'source': 'egtb:' + str(src), 'time': 0.0,
                                              'nodes': 0, 'depth': 0, 'nps': 0, 'info': str(eg_move)}
                    print(f"[egtb] 使用残局库走法: {eg_move} (源: {src})")
                    return eg_move

            return self.iterative_deepening_search_single()
        finally:
            # 无论是否超时，都必须清掉本次搜索的有效时间预算，
            # 避免污染下一次搜索（尤其是直接调用 alpha_beta 的诊断路径）。
            self._effective_time_limit = None

    def iterative_deepening_search_single(self):
        """单线程迭代加深搜索（带开局库支持、智能时间管理和Aspiration Windows）"""

        # Increment search generation for TT aging
        self.search_generation += 1

        # Adaptive time management - adjust thinking time based on position
        adaptive_time = self.get_adaptive_thinking_time()
        # 让内部节点也遵守同样的预算（原来只有根节点检查自适应时间，
        # alpha_beta/quiescence 仍用固定 thinking_time，导致预算被突破）
        self._effective_time_limit = adaptive_time

        self.nodes_searched = 0
        start_time = _time()

        # 清空killer moves和history table（R5: C 数组为事实源，公开属性为兼容镜像）
        for i in range(128):
            self._km[i] = 0
        # 保留部分history信息，但衰减（int64 整除，与旧 dict 版逐位一致）
        for i in range(65536):
            if self._hist[i]:
                self._hist[i] //= 8
        self.killer_moves = [[None, None] for _ in range(self.max_ply)]
        self.history_table = {k: self._hist[k] for k in self.history_table}

        moves = self._lc_filter_packed(self._legal_moves_packed())
        if not moves:
            self._effective_time_limit = None
            return None

        best_move = None
        best_value = float('-inf') if self.current_player == 'red' else float('inf')

        # 走法排序
        moves = self.order_moves(moves, 0)

        is_red = (self.current_player == 'red')
        # 软时间早停状态: 记录上一层 best move 以判定"稳定", 软时间=预算*系数
        _prev_best_move = None
        _soft_stopped = False
        _soft_time = (adaptive_time * self.soft_time_factor) if self.use_soft_time else 0.0
        for depth in range(1, self.search_depth + 1):
            # #2 根着法跨层复用：上一层 best_move 置于首位。根窗口每层重排，
            # 上一层的 PV 首要候选优先搜索可改善 PVS/LMR 的裁剪效率。
            if self.use_root_best_ordering and best_move is not None and best_move in moves:
                moves = [best_move] + [m for m in moves if m != best_move]

            # Aspiration Windows（#2b 渐进加窗：失败时按方向扩窗再试，而非整层全窗重搜）
            if depth == 1:
                aspiration_alpha = float('-inf')
                aspiration_beta = float('inf')
                use_aspiration = False
            else:
                window = 50  # 约半个兵
                aspiration_alpha = best_value - window
                aspiration_beta = best_value + window
                use_aspiration = True

            # 渐进加窗最多 4 次尝试（50→200→800→全窗），旧行为仅 2 次（窄窗→全窗）
            max_attempts = 4 if (use_aspiration and self.progressive_aspiration) else 2
            for attempt in range(max_attempts):
                current_best_move = None
                current_best_value = float('-inf') if is_red else float('inf')

                for move in moves:
                    start_row = move & 15
                    start_col = (move >> 4) & 15
                    end_row = (move >> 8) & 15
                    end_col = (move >> 12) & 15
                    captured_piece = self.make_move(start_row, start_col, end_row, end_col, track_check=False)

                    eval_score = self.alpha_beta_search(
                        depth - 1,
                        aspiration_alpha,
                        aspiration_beta,
                        self.current_player == 'red',  # make_move 后 current_player 已是对方（子节点）
                        start_time,
                        ply=1,
                        allow_null_move=True,
                        extensions=0
                    )

                    self.undo_move(start_row, start_col, end_row, end_col, captured_piece)

                    # 时间检查 - 使用自适应时间（stop_requested 供 UCI stop 中断）
                    if self.stop_requested or _time() - start_time > adaptive_time:
                        self._effective_time_limit = None
                        # 中途超时：回传"实际完成"的深度（上一层 depth-1）
                        _st = _time() - start_time
                        self.last_search_stats = {
                            'source': 'search_timeout', 'time': round(_st, 2),
                            'nodes': self.nodes_searched, 'depth': max(depth - 1, 0),
                            'nps': int(self.nodes_searched / _st) if _st > 0 else 0,
                            'score': best_value,
                        }
                        return _mv2t(best_move or moves[0])

                    if (is_red and eval_score > current_best_value) or \
                            (not is_red and eval_score < current_best_value):
                        current_best_value = eval_score
                        current_best_move = move

                # 判断 aspiration 是否越界
                if use_aspiration and (current_best_value <= aspiration_alpha or
                                       current_best_value >= aspiration_beta):
                    if attempt < max_attempts - 1:
                        if self.progressive_aspiration:
                            # 按失败方向扩窗 4 倍；到最后一轮仍未收敛则全窗
                            if attempt == max_attempts - 2:
                                aspiration_alpha = float('-inf')
                                aspiration_beta = float('inf')
                            else:
                                w = aspiration_beta - best_value if current_best_value >= aspiration_beta \
                                    else best_value - aspiration_alpha
                                w *= 4
                                aspiration_alpha = best_value - w
                                aspiration_beta = best_value + w
                        else:
                            # 旧行为：第一次失败即整层全窗重搜
                            aspiration_alpha = float('-inf')
                            aspiration_beta = float('inf')
                        continue

                break

            if current_best_move:
                best_move = current_best_move
                best_value = current_best_value

            # 时间检查 - 使用自适应时间（stop_requested 供 UCI stop 中断）
            if self.stop_requested or _time() - start_time > adaptive_time:
                break

            # 软时间早停: 已完整搜完 soft_min_depth 层、best move 与上一层相同、
            # 且已用满软时间 => 提前返回。当前 depth 是"完整完成层", 结果安全;
            # 硬时间(adaptive_time)仍是上限, 保证不会超过预算。
            if (self.use_soft_time and depth >= self.soft_min_depth
                    and _prev_best_move is not None and best_move == _prev_best_move
                    and _time() - start_time > _soft_time):
                _soft_stopped = True
                break
            _prev_best_move = best_move

        search_time = _time() - start_time
        nps = int(self.nodes_searched / search_time) if search_time > 0 else 0
        self.last_search_stats = {'source': 'search', 'time': round(search_time, 2),
                                  'nodes': self.nodes_searched, 'depth': depth,
                                  'nps': nps, 'score': best_value,
                                  'soft': _soft_stopped}
        print(f"AI思考时间: {search_time:.2f}秒")
        print(f"搜索深度: {depth}, 搜索节点: {self.nodes_searched}")
        print(f"评估分数: {best_value}")

        self._effective_time_limit = None
        return _mv2t(best_move) if best_move else None

    def order_moves(self, moves, ply=0, tt_move=None):
        """走法排序：使用TT move、MVV-LVA、Killer moves和History heuristic"""
        cdef int ply_i = ply
        # score 含 attacker_value/100 的浮点运算，保持 Python 数值语义
        # M1: TT best_move 对外是 4-tuple（门禁兼容），入口解码回 A4 打包 int
        if tt_move is not None and not isinstance(tt_move, int):
            tt_move = tt_move[0] | (tt_move[1] << 4) | (tt_move[2] << 8) | (tt_move[3] << 12)
        # 局部引用绑定，避免 key 函数里重复属性查找
        cb = self._cb
        killers = self.killer_moves
        hist = self.history_table
        max_ply = self.max_ply
        pv = _PV
        tt = tt_move

        def _score(move):
            # TT move (transposition table) gets highest priority
            if tt and move == tt:
                return 1000000  # Extremely high score to ensure it's tried first
            sr = move & 15
            sc = (move >> 4) & 15
            er = (move >> 8) & 15
            ec = (move >> 12) & 15
            sv = cb[sr][sc]
            tv = cb[er][ec]
            if sv < 0: sv = -sv
            if tv < 0: tv = -tv
            if tv != 0:
                # 1. 吃子走法优先 - MVV-LVA。P3-A: 读 _cb, 价值查 _PV 数组
                return 10000 + pv[tv] - pv[sv] / 100
            score = 0
            # 2. Killer moves - 非吃子但导致剪枝的走法
            if ply_i < max_ply:
                if move == killers[ply_i][0]:
                    score += 9000  # 第一个killer move
                elif move == killers[ply_i][1]:
                    score += 8000  # 第二个killer move
            # 3. History heuristic - 历史上表现好的走法（A4: 键=打包走法）
            if move in hist:
                score += hist[move]
            return score

        # 按分数降序稳定排序：key= 免去 (score,move) 元组列表与二次 list 分配；
        # score 语义与原实现逐位一致，稳定排序保证同分走法顺序不变
        moves.sort(key=_score, reverse=True)
        return moves

    cpdef update_killer_moves(self, int move, int ply):
        """更新killer moves表。P3-A: 读 _cb。
        R2: def->cpdef（类型化参数），搜索热路径 C 内调用不再跨 Python 边界。"""
        cdef int ply_i = ply
        if ply_i >= self.max_ply:
            return

        # 如果这个走法不是吃子且不在killer moves中（A4: 打包走法位提取）
        if self._cb[(move >> 8) & 15][(move >> 12) & 15] == 0:
            # R5: C 数组为事实源（0=none），公开 killer_moves 为兼容镜像
            if move != self._km[2 * ply_i]:
                self._km[2 * ply_i + 1] = self._km[2 * ply_i]
                self._km[2 * ply_i] = move
                self.killer_moves[ply_i][1] = self.killer_moves[ply_i][0]
                self.killer_moves[ply_i][0] = move

    cpdef update_history(self, int move, int depth):
        """更新history heuristic表（A4: 键=打包走法）。
        R2: def->cpdef（类型化参数），搜索热路径 C 内调用不再跨 Python 边界。
        R5: C 数组 _hist 为事实源（int64 与旧 dict 版同算术），公开 history_table 为兼容镜像。"""
        cdef int depth_i = depth
        cdef object move_key = move
        if move < 65536:
            # 深度越大，权重越高
            self._hist[move] += depth_i * depth_i
            self.history_table[move_key] = self._hist[move]

    cpdef _reset_search_state_c(self):
        """R5: 清空 C 侧 killer/history（公开属性重置后调用，保证两侧同零）。"""
        for i in range(128):
            self._km[i] = 0
        for i in range(65536):
            self._hist[i] = 0

    # ---- R6: C 级重复簿记（开地址 + 墓碑，count 语义与 _pos_count 严格一致）----
    cdef void _rep_reset_c(self) except *:
        """R6: 清 C 级判重簿记。_zkey_c 由 recalc_zobrist 兜底同步
        （init_board 先清簿记后重算 key；此刻 _zobrist_key 可能尚未赋值）。"""
        cdef int i
        self._ph_len = 0
        for i in range(1048576):
            self._ru[i] = 0
        self._zkey_c = 0

    # 注意：本族函数禁止用 except -1——-1 是"未命中"的合法返回值，
    # Cython 会把调用点的合法 -1 误判为异常（__PYX_ERR），导致搜索中途
    # 抛 SystemError/状态损坏（R6 首版 0xC0000005 根因）。
    # R6 修复(2026-12-04)：表容量 16384→1<<20；_rep_slot_c 加探测上限=容量，
    # 表被活跃+墓碑填满（无 _ru==0 空槽）时 insert 返回 -2（放弃该 key 簿记）、
    # query 返回 -1（漏判重），杜绝开地址探测死循环——depth-12 中局不同局面数
    # 远超旧容量 16384 即触发死循环卡死 UI 的根因。降级仅少剪枝，不影响走法正确性。
    cdef int _rep_slot_c(self, unsigned long long k, bint for_insert) except *:
        cdef int i
        cdef int n
        i = <int>((k ^ (k >> 32)) & 1048575)
        n = 0
        if for_insert:
            while self._ru[i] == 1:
                if self._rk[i] == k:
                    return i
                i = (i + 1) & 1048575
                n += 1
                if n >= 1048576:
                    return -2
            return i
        while self._ru[i] != 0:
            if self._ru[i] == 1 and self._rk[i] == k:
                return i
            i = (i + 1) & 1048575
            n += 1
            if n >= 1048576:
                return -1
        return -1

    cdef void _rep_inc_c(self, unsigned long long k) except *:
        cdef int i = self._rep_slot_c(k, 1)
        if i < 0:
            return  # 表满：放弃该 key 判重簿记（安全降级，不影响走法正确性）
        if self._ru[i] == 1:
            self._rc[i] += 1
        else:
            self._ru[i] = 1
            self._rk[i] = k
            self._rc[i] = 1

    cdef void _rep_dec_c(self, unsigned long long k) except *:
        cdef int i = self._rep_slot_c(k, 0)
        if i >= 0:
            self._rc[i] -= 1
            if self._rc[i] <= 0:
                self._ru[i] = 2
                self._rc[i] = 0

    cdef int _rep_get_c(self, unsigned long long k) except *:
        cdef int i = self._rep_slot_c(k, 0)
        if i >= 0:
            return self._rc[i]
        return 0

    def get_capture_moves(self):
        """只生成吃子走法（顺序与 get_piece_moves 逐位过滤后一致）。"""
        cdef int i, j, s, a, v, k, d, e, nr, nc, t, ro, co
        cdef int sr, sc, er, ec
        cdef bint up, want_red
        moves = []
        player = self.current_player
        want_red = (player == 'red')

        for i in range(10):
            for j in range(9):
                v = self._cb[i][j]
                if v == 0 or not ((want_red and v > 0) or ((not want_red) and v < 0)):
                    continue
                up = v > 0
                a = v if up else -v
                s = i * 9 + j

                if a == 1:
                    if up:
                        _cap_steps(self, i, j, &_KG_RED[s][0], 4, up, True, moves)
                    else:
                        _cap_steps(self, i, j, &_KG_BLK[s][0], 4, up, True, moves)
                elif a == 2:
                    if up:
                        _cap_steps(self, i, j, &_AD_RED[s][0], 4, up, False, moves)
                    else:
                        _cap_steps(self, i, j, &_AD_BLK[s][0], 4, up, False, moves)
                elif a == 3:
                    for k in range(4):
                        d = _BP_DEST[s][k]
                        if d < 0:
                            continue
                        e = _BP_EYE[s][k]
                        if e >= 0 and self._cb[e // 9][e - (e // 9) * 9] != 0:
                            continue
                        nr = d // 9
                        nc = d - nr * 9
                        if (up and nr >= 5) or ((not up) and nr <= 4):
                            continue
                        t = self._cb[nr][nc]
                        if t == 0 or ((t > 0) == up):
                            continue
                        moves.append(i | (j << 4) | (nr << 8) | (nc << 12))
                elif a == 4:
                    ro = self._RO[i]
                    co = self._CO[j]
                    _cap_cols(self, i, j, _RR[j][ro], True, up, moves)
                    _cap_rows(self, i, j, _RD[i][co], True, up, moves)
                    _cap_cols(self, i, j, _RL[j][ro], False, up, moves)
                    _cap_rows(self, i, j, _RU[i][co], False, up, moves)
                elif a == 5:
                    for k in range(8):
                        d = _KN_DEST[s][k]
                        if d < 0:
                            continue
                        e = _KN_LEG[s][k]
                        if e >= 0 and self._cb[e // 9][e - (e // 9) * 9] != 0:
                            continue
                        nr = d // 9
                        nc = d - nr * 9
                        t = self._cb[nr][nc]
                        if t == 0 or ((t > 0) == up):
                            continue
                        moves.append(i | (j << 4) | (nr << 8) | (nc << 12))
                elif a == 6:
                    ro = self._RO[i]
                    co = self._CO[j]
                    _cap_cols(self, i, j, _CR[j][ro], True, up, moves)
                    _cap_rows(self, i, j, _CD[i][co], True, up, moves)
                    _cap_cols(self, i, j, _CL[j][ro], False, up, moves)
                    _cap_rows(self, i, j, _CU[i][co], False, up, moves)
                elif a == 7:
                    if up:
                        _cap_steps(self, i, j, &_PW_RED[s][0], 3, up, False, moves)
                    else:
                        _cap_steps(self, i, j, &_PW_BLK[s][0], 3, up, False, moves)

        # 合法性过滤（照面/牵制修复，与 get_all_legal_moves 同源）：
        # 已被将军 => 全部 make/check/undo；未被将军 => 仅过滤「起点在将的行列或象眼、
        # 或终点在将的行列」的着法，其余吃子着法绝不暴露将，直接保留。
        cdef bint in_chk, sensitive
        cdef int kr, kc
        in_chk = self.is_in_check(player)
        if want_red:
            kr = self._KR
            kc = self._KC
        else:
            kr = self._BR
            kc = self._BC
        valid_moves = []
        for move in moves:
            sr = move & 15
            sc = (move >> 4) & 15
            er = (move >> 8) & 15
            ec = (move >> 12) & 15
            sensitive = in_chk or (sr == kr) or (sc == kc) or (er == kr) or (ec == kc)
            if (not sensitive) and (sr == kr - 1 or sr == kr + 1) and (sc == kc - 1 or sc == kc + 1):
                sensitive = True
            if sensitive:
                captured_piece = self.make_move(sr, sc, er, ec, track_check=False)
                if not self.is_in_check(player):
                    valid_moves.append(move)
                self.undo_move(sr, sc, er, ec, captured_piece)
            else:
                valid_moves.append(move)
        return valid_moves

    cdef double _q_search(self, double alpha, double beta, int depth, double start_time,
                          bint maximizing, int ply) except *:
        """R2: C 级 quiescence 核心（类型化局部量，递归留在 C 内），语义与公开
        quiescence_search 逐字一致。stand_pat 用 double + has_sp 标志
        （原 stand_pat is not None 判定）。

        与 alpha_beta_search 同一套绝对分数口径（红正黑负）；ply 为距根的
        绝对半回合数（#3）：将死分数同源用 MATE-ply。
        """
        cdef int vv, qi, mv, start_row, start_col, end_row, end_col
        cdef double limit, stand_pat, score, mv_d, victim_value
        cdef double delta_margin
        cdef bint in_check, has_sp, wide_window
        cdef int mate_ply
        cdef signed char capc  # R5: C make/undo 的被吃子 code（0='.'）
        self.nodes_searched += 1

        # 时间检查（遵守自适应时间预算；stop_requested 供 UCI stop 中断）
        limit = <double>(self._effective_time_limit or self.thinking_time)
        if self.stop_requested or _time() - start_time > limit:
            return self._eval_board_c()

        # 深度限制
        if depth >= self.max_quiescence_depth:
            return self._eval_board_c()

        # 被将军时不能站着评估（局面不平静），必须搜索全部应将走法
        # R4: C 核（等价 is_in_check(self.current_player)）
        in_check = self._is_in_check_c(self.current_player == 'red')
        has_sp = 0
        if not in_check:
            stand_pat = self._eval_board_c()
            has_sp = 1
            if maximizing:
                if stand_pat >= beta:
                    return beta
                if stand_pat > alpha:
                    alpha = stand_pat
            else:
                if stand_pat <= alpha:
                    return alpha
                if stand_pat < beta:
                    beta = stand_pat

        # R1: per-ply 缓冲 — 被将军时搜全部合法应将，否则只搜吃子；
        # 走法表存 _mvbufs[ply]，在更深递归期间存活，不逐节点物化 list；
        # ply >= 64 时防御性回退旧 list 路径。
        cdef bint q1use = ply < 64
        cdef unsigned int* q1buf = NULL
        cdef list q1list = None
        cdef int n_q
        if q1use:
            q1buf = &self._mvbufs[ply][0]
            if in_check:
                n_q = self._gen_legal_moves_buf(q1buf, None)
            else:
                n_q = self._gen_capture_moves_buf(q1buf)
            if n_q:
                # 排序吃子走法（与原实现一致传 q-depth 作 killer 索引）
                self._sort_moves_buf(q1buf, n_q, depth, None)
        else:
            q1list = self._legal_moves_packed() if in_check else self.get_capture_moves()
            if q1list:
                q1list = self.order_moves(q1list, depth)
            n_q = len(q1list)

        if n_q == 0:
            if in_check:
                # 与 alpha_beta_search 同源量级; 开关关闭时保留旧绝对值
                mv_d = self.MATE_VALUE if self.use_mate_score else 100000
                # #3 将死距离用绝对 ply，与主线一致；关闭时用局部 depth（旧行为）
                mate_ply = ply if self.unify_mate_ply else depth
                return (-mv_d + mate_ply) if maximizing else (mv_d - mate_ply)
            return stand_pat

        # Delta pruning：非将军节点，若 stand_pat + 吃子收益 + 余量 都无法越过
        # 当前 alpha/beta，则该吃子不可能改善结果，直接跳过。绝对分口径下：
        # 极大方(红)分数越高越好，极小方(黑)分数越低越好。
        # 注意被将军时 stand_pat 为 None 且必须搜全部应将，故跳过剪枝。
        delta_margin = self.delta_margin
        wide_window = (beta - alpha) >= self.delta_min_window
        # R3: 移除 R2 保留的死调用 get_piece_values()（无副作用、返回值未用，
        # 每 q 节点省一次 def 跨界）
        for qi in range(n_q):
            mv = q1buf[qi] if q1use else q1list[qi]
            start_row = mv & 15
            start_col = (mv >> 4) & 15
            end_row = (mv >> 8) & 15
            end_col = (mv >> 12) & 15
            if (self.use_delta_pruning and wide_window and not in_check
                    and has_sp):
                vv = self._cb[end_row][end_col]
                if vv < 0: vv = -vv
                victim_value = _PV[vv]  # P3-A: 读 _cb (0 空 -> 0)
                if maximizing:
                    if stand_pat + victim_value + delta_margin < alpha:
                        continue
                else:
                    if stand_pat - victim_value - delta_margin > beta:
                        continue
            capc = self._make_move_c(start_row, start_col, end_row, end_col)

            # 轮到对方，maximizing 取反；alpha/beta 不取负（绝对分数口径）
            score = self._q_search(alpha, beta, depth + 1, start_time, not maximizing, ply + 1)

            self._undo_move_c(start_row, start_col, end_row, end_col, capc)

            if maximizing:
                if score >= beta:
                    return beta
                if score > alpha:
                    alpha = score
            else:
                if score <= alpha:
                    return alpha
                if score < beta:
                    beta = score

        return alpha if maximizing else beta

    def quiescence_search(self, alpha, beta, depth, start_time, maximizing_player=True, ply=0):
        """静态搜索 - 与 alpha_beta_search 同一套绝对分数口径（红正黑负）。
        R2: 公开薄包装；热路径递归走 C 级 _q_search。"""
        return self._q_search(alpha, beta, depth, start_time, maximizing_player, ply)

    # ===== R3: C 级评估链 =====
    # 语义与公开 evaluate_board 逐字一致；子项走 cdef 核（类型化参数），
    # 攻击掩码直读 _atk_red/_atk_black C 数组（不分配 4-tuple），
    # 消除每叶子 ~10 次 def 边界跨界。公开子项方法保持原 body 供外部 A/B。

    cdef double _eval_board_c(self) except *:
        cdef double score
        cdef int red_mobility, black_mobility
        cdef unsigned long long rlo, rhi, blo, bhi
        score = self._mat_pst_score
        if self.use_mobility_eval:
            red_mobility = len(self.get_all_legal_moves('red'))
            black_mobility = len(self.get_all_legal_moves('black'))
            score += (red_mobility - black_mobility) * 5
        score += self._eval_ks_c(1)
        score -= self._eval_ks_c(0)
        self._build_bitmaps()
        rlo = self._atk_red[0]
        rhi = self._atk_red[1]
        blo = self._atk_black[0]
        bhi = self._atk_black[1]
        score += self._eval_center_c(rlo, rhi, blo, bhi)
        score += self._eval_threats_c(rlo, rhi, blo, bhi)
        score += self._eval_rooks_c()
        score += self._eval_connrooks_c()
        score += self._eval_passed_c()
        score += self._eval_coord_c()
        score += self._eval_pawn_c()
        return score

    cdef double _eval_ks_c(self, bint want_red) except *:
        """king_safety bitmask 无关项（body 与 evaluate_king_safety 逐字一致）。"""
        cdef int i, j, dr, dc, nr, nc, king_row, king_col
        cdef int defenders = 0, advance, v
        cdef signed char king_code
        cdef bint found = False
        cdef double safety_score = 0
        king_code = 1 if want_red else -1
        king_row = king_col = -1
        for i in range(10):
            for j in range(9):
                if self._cb[i][j] == king_code:
                    king_row = i
                    king_col = j
                    found = True
                    break
            if found:
                break
        if not found:
            return 0
        defenders = 0
        for dr in (-1, 0, 1):
            for dc in (-1, 0, 1):
                if dr == 0 and dc == 0:
                    continue
                nr, nc = king_row + dr, king_col + dc
                if 0 <= nr < 10 and 0 <= nc < 9:
                    v = self._cb[nr][nc]
                    if v != 0 and ((want_red and v > 0) or ((not want_red) and v < 0)):
                        defenders += 1
        safety_score += defenders * 15
        advance = king_row if want_red else (9 - king_row)
        safety_score -= advance * 20
        if self.use_king_check_penalty and self.is_in_check('red' if want_red else 'black'):
            safety_score -= 200
        return safety_score

    cdef double _eval_center_c(self, unsigned long long rlo, unsigned long long rhi,
                               unsigned long long blo, unsigned long long bhi) except *:
        """center_control bitmask 路径（body 与 evaluate_center_control bm 分支逐字一致）。"""
        cdef int row, col, v, sidx
        cdef double score = 0
        if not self.use_control_eval:
            for row in (4, 5):
                for col in (3, 4, 5):
                    v = self._cb[row][col]
                    if v != 0:
                        score += 5 if v > 0 else -5
            return score
        for row in (4, 5):
            for col in (3, 4, 5):
                sidx = row * 9 + col
                if _atk_has(rlo, rhi, sidx):
                    score += 3
                if _atk_has(blo, bhi, sidx):
                    score -= 3
                v = self._cb[row][col]
                if v != 0:
                    score += 2 if v > 0 else -2
        return score

    cdef double _eval_threats_c(self, unsigned long long rlo, unsigned long long rhi,
                                unsigned long long blo, unsigned long long bhi) except *:
        """threats bitmask 路径（body 与 evaluate_threats bm 分支逐字一致）。"""
        cdef int i, j, v, a, sidx
        cdef bint is_red, attacked, defended
        cdef double hang_scale, penalty
        cdef double score = 0
        hang_scale = 0.3 if self.threat_hanging_scale is None else self.threat_hanging_scale
        for i in range(10):
            for j in range(9):
                v = self._cb[i][j]
                if v == 0:
                    continue
                is_red = v > 0
                a = v if is_red else -v
                if self.threat_exclude_king and a == 1:
                    continue
                piece_value = _PV[a]
                sidx = i * 9 + j
                attacked = _atk_has(blo, bhi, sidx) if is_red else _atk_has(rlo, rhi, sidx)
                if attacked:
                    defended = _atk_has(rlo, rhi, sidx) if is_red else _atk_has(blo, bhi, sidx)
                    penalty = piece_value * (0.05 if defended else hang_scale)
                    score -= penalty if is_red else -penalty
        return score

    cdef double _eval_rooks_c(self) except *:
        """rook_positioning（body 与 evaluate_rook_positioning 逐字一致）。"""
        cdef int col
        cdef double score = 0
        for col in range(9):
            if self._rook_col[0][col]:
                if not self._pawn_col[0][col] and not self._pawn_col[1][col]:
                    score += 25 * self._rook_col[0][col]
                elif not self._pawn_col[0][col]:
                    score += 15 * self._rook_col[0][col]
            if self._rook_col[1][col]:
                if not self._pawn_col[0][col] and not self._pawn_col[1][col]:
                    score -= 25 * self._rook_col[1][col]
                elif not self._pawn_col[1][col]:
                    score -= 15 * self._rook_col[1][col]
        return score

    cdef double _eval_connrooks_c(self) except *:
        """connected_rooks（body 与 evaluate_connected_rooks 逐字一致）。"""
        cdef int ci, s1, s2, r1, r2, c1, c2, lo, hi, mask
        cdef bint connected
        cdef double score = 0
        for ci in range(2):
            if self._n_rook[ci] != 2:
                continue
            s1 = self._rook_sq[ci][0]
            s2 = self._rook_sq[ci][1]
            r1 = s1 // 9
            c1 = s1 - r1 * 9
            r2 = s2 // 9
            c2 = s2 - r2 * 9
            connected = False
            if r1 == r2:
                lo = c1 if c1 < c2 else c2
                hi = c2 if c1 < c2 else c1
                mask = 0 if hi - lo <= 1 else ((1 << (hi - lo - 1)) - 1) << (lo + 1)
                connected = (self._RO[r1] & mask) == 0
            elif c1 == c2:
                lo = r1 if r1 < r2 else r2
                hi = r2 if r1 < r2 else r1
                mask = 0 if hi - lo <= 1 else ((1 << (hi - lo - 1)) - 1) << (lo + 1)
                connected = (self._CO[c1] & mask) == 0
            if connected:
                score += 30 if ci == 0 else -30
        return score

    cdef double _eval_passed_c(self) except *:
        """passed_pawns（body 与 evaluate_passed_pawns 逐字一致）。"""
        cdef int row, col, check_col, check_row, v
        cdef bint is_passed
        cdef double score = 0
        for row in range(10):
            for col in range(9):
                v = self._cb[row][col]
                if v == 7:
                    if row >= 5:
                        is_passed = True
                        for check_col in (col - 1, col, col + 1):
                            if 0 <= check_col < 9:
                                for check_row in range(row + 1, 10):
                                    if self._cb[check_row][check_col] == -7:
                                        is_passed = False
                                        break
                            if not is_passed:
                                break
                        if is_passed:
                            score += 15 + (row - 5) * 5
                elif v == -7:
                    if row <= 4:
                        is_passed = True
                        for check_col in (col - 1, col, col + 1):
                            if 0 <= check_col < 9:
                                for check_row in range(0, row):
                                    if self._cb[check_row][check_col] == 7:
                                        is_passed = False
                                        break
                            if not is_passed:
                                break
                        if is_passed:
                            score -= 15 + (4 - row) * 5
        return score

    cdef double _eval_coord_c(self) except *:
        """piece_coordination（body 与 evaluate_piece_coordination 逐字一致）。"""
        cdef int ci, h, c, sh, sc, hr, hc, sr, cc
        cdef double score = 0
        for ci in range(2):
            for h in range(self._n_horse[ci]):
                sh = self._horse_sq[ci][h]
                hr = sh // 9
                hc = sh - hr * 9
                for c in range(self._n_cannon[ci]):
                    sc = self._cannon_sq[ci][c]
                    sr = sc // 9
                    cc = sc - sr * 9
                    if abs(hr - sr) + abs(hc - cc) <= 3:
                        score += 10 if ci == 0 else -10
        return score

    cdef double _eval_pawn_c(self) except *:
        """pawn_structure（body 与 evaluate_pawn_structure 逐字一致）。"""
        cdef int col, rp, bp
        cdef bint has_neighbor
        cdef double score = 0
        for col in range(9):
            rp = self._pawn_col[0][col]
            bp = self._pawn_col[1][col]
            if rp >= 2:
                score -= 15 * (rp - 1)
            if bp >= 2:
                score += 15 * (bp - 1)
        for col in range(9):
            rp = self._pawn_col[0][col]
            bp = self._pawn_col[1][col]
            if rp > 0:
                has_neighbor = ((col > 0 and self._pawn_col[0][col - 1] > 0) or
                                (col < 8 and self._pawn_col[0][col + 1] > 0))
                if not has_neighbor:
                    score -= 8 * rp
            if bp > 0:
                has_neighbor = ((col > 0 and self._pawn_col[1][col - 1] > 0) or
                                (col < 8 and self._pawn_col[1][col + 1] > 0))
                if not has_neighbor:
                    score += 8 * bp
        return score

    def evaluate_board(self):
        """评估棋盘状态（增强版：包含子力、位置、机动性、王安全、威胁检测等）

        注意：将死判定由搜索层（alpha_beta_search / quiescence）负责，
        这里不再重复做两次全量合法走法生成 —— 那是叶子节点最大的浪费。
        R3: body 下沉 _eval_board_c（逐字一致），本方法退化为公开薄包装。
        """
        return self._eval_board_c()

    cdef void _build_bitmaps(self) except *:
        """M2atk: 用增量 _RO/_CO + M2a 预生成表重建 90-bit 攻击掩码。

        逐子生成攻击目标位，不分配 move list / tuple / set；目标格为己方棋子
        时跳过（与 m2bc 的 _emit_* 语义一致），末尾补将帅照面两格。
        """
        cdef int r, c, s, v, a, k, d, e, nr, nc, t
        cdef int ro, co, lo, hi, n, mask
        cdef bint up, blocked
        cdef unsigned long long ra[2], ba[2]
        cdef unsigned long long* out

        ra[0] = 0
        ra[1] = 0
        ba[0] = 0
        ba[1] = 0
        for r in range(10):
            for c in range(9):
                v = self._cb[r][c]
                if v == 0:
                    continue
                up = v > 0
                a = v if up else -v
                s = r * 9 + c
                if up:
                    out = &ra[0]
                else:
                    out = &ba[0]

                if a == 1:
                    if up:
                        _atk_steps(self, r, c, &_KG_RED[s][0], 4, up, True, out)
                    else:
                        _atk_steps(self, r, c, &_KG_BLK[s][0], 4, up, True, out)
                elif a == 2:
                    if up:
                        _atk_steps(self, r, c, &_AD_RED[s][0], 4, up, False, out)
                    else:
                        _atk_steps(self, r, c, &_AD_BLK[s][0], 4, up, False, out)
                elif a == 3:
                    for k in range(4):
                        d = _BP_DEST[s][k]
                        if d < 0:
                            continue
                        e = _BP_EYE[s][k]
                        if e >= 0 and self._cb[e // 9][e - (e // 9) * 9] != 0:
                            continue
                        nr = d // 9
                        nc = d - nr * 9
                        if (up and nr >= 5) or ((not up) and nr <= 4):
                            continue
                        t = self._cb[nr][nc]
                        if t != 0 and ((t > 0) == up):
                            continue
                        _atk_set(out, d)
                elif a == 4:
                    ro = self._RO[r]
                    co = self._CO[c]
                    _atk_cols(self, r, c, _RR[c][ro], True, up, out)
                    _atk_rows(self, r, c, _RD[r][co], True, up, out)
                    _atk_cols(self, r, c, _RL[c][ro], False, up, out)
                    _atk_rows(self, r, c, _RU[r][co], False, up, out)
                elif a == 5:
                    for k in range(8):
                        d = _KN_DEST[s][k]
                        if d < 0:
                            continue
                        e = _KN_LEG[s][k]
                        if e >= 0 and self._cb[e // 9][e - (e // 9) * 9] != 0:
                            continue
                        nr = d // 9
                        nc = d - nr * 9
                        t = self._cb[nr][nc]
                        if t != 0 and ((t > 0) == up):
                            continue
                        _atk_set(out, d)
                elif a == 6:
                    ro = self._RO[r]
                    co = self._CO[c]
                    _atk_cols(self, r, c, _CR[c][ro], True, up, out)
                    _atk_rows(self, r, c, _CD[r][co], True, up, out)
                    _atk_cols(self, r, c, _CL[c][ro], False, up, out)
                    _atk_rows(self, r, c, _CU[r][co], False, up, out)
                elif a == 7:
                    if up:
                        _atk_steps(self, r, c, &_PW_RED[s][0], 3, up, False, out)
                    else:
                        _atk_steps(self, r, c, &_PW_BLK[s][0], 3, up, False, out)

        # 将帅照面：红帅 +1, 黑将 -1（与 m2bc _build_attack_maps 末尾一致）
        lo = 0
        hi = 0
        blocked = False
        if self._KR >= 0 and self._BR >= 0 and self._KC == self._BC:
            lo = self._KR if self._KR < self._BR else self._BR
            hi = self._BR if self._KR < self._BR else self._KR
            n = hi - lo - 1
            if n > 0:
                co = self._CO[lo]
                mask = ((1 << n) - 1) << (lo + 1)
                blocked = (co & mask) != 0
            if not blocked:
                _atk_set(&ra[0], self._BR * 9 + self._BC)
                _atk_set(&ba[0], self._KR * 9 + self._KC)

        self._atk_red[0] = ra[0]
        self._atk_red[1] = ra[1]
        self._atk_black[0] = ba[0]
        self._atk_black[1] = ba[1]

    def _build_attack_masks(self):
        """返回 (red_lo, red_hi, black_lo, black_hi) 四个 64-bit 攻击字。"""
        self._build_bitmaps()
        return (self._atk_red[0], self._atk_red[1],
                self._atk_black[0], self._atk_black[1])

    def _build_attack_maps(self):
        """一次遍历生成红黑双方的攻击格集合。

        原实现里 is_under_attack / is_defended 对每个棋子都重扫全盘并
        生成对方所有走法，复杂度 O(棋子数^2)，是最大的性能瓶颈。
        改为一次生成 attack map 后 O(1) 查询，语义保持一致。
        """
        cdef int i, j, r, lo, hi, col, v
        cdef int kr, kc, br, bc
        red_attacks = set()
        black_attacks = set()
        for i in range(10):
            for j in range(9):
                v = self._cb[i][j]
                if v == 0:
                    continue
                targets = red_attacks if v > 0 else black_attacks
                for mv in self.get_piece_moves(i, j):
                    targets.add(((mv >> 8) & 15, (mv >> 12) & 15))

        # 将帅照面：红帅 +1, 黑将 -1
        kr = kc = br = bc = -1
        for i in range(10):
            for j in range(9):
                if self._cb[i][j] == 1:
                    kr = i
                    kc = j
                elif self._cb[i][j] == -1:
                    br = i
                    bc = j
        if kr >= 0 and br >= 0 and kc == bc:
            col = kc
            lo, hi = sorted((kr, br))
            if all(self._cb[r][col] == 0 for r in range(lo + 1, hi)):
                red_attacks.add((br, bc))
                black_attacks.add((kr, kc))

        return red_attacks, black_attacks

    def evaluate_threats(self, attack_maps=None):
        """评估威胁 - 悬挂棋子和受攻击的棋子（位掩码/集合双口径）"""
        cdef int i, j, v, a, sidx
        cdef bint is_red, bm = False
        cdef unsigned long long rlo = 0, rhi = 0, blo = 0, bhi = 0
        score = 0
        if attack_maps is None:
            attack_maps = self._build_attack_maps()
        if len(attack_maps) == 4:
            bm = True
            rlo, rhi, blo, bhi = attack_maps
        else:
            red_attacks, black_attacks = attack_maps

        hang_scale = 0.3 if self.threat_hanging_scale is None else self.threat_hanging_scale
        for i in range(10):
            for j in range(9):
                v = self._cb[i][j]
                if v == 0:
                    continue
                is_red = v > 0
                a = v if is_red else -v
                # 将帅被“将军”应由搜索层的将死判定处理，静态评估里不再罚巨额分
                if self.threat_exclude_king and a == 1:
                    continue
                piece_value = _PV[a]

                sidx = i * 9 + j
                if bm:
                    attacked = _atk_has(blo, bhi, sidx) if is_red else _atk_has(rlo, rhi, sidx)
                else:
                    attacked = ((i, j) in black_attacks) if is_red else ((i, j) in red_attacks)
                if attacked:
                    if bm:
                        defended = _atk_has(rlo, rhi, sidx) if is_red else _atk_has(blo, bhi, sidx)
                    else:
                        defended = ((i, j) in red_attacks) if is_red else ((i, j) in black_attacks)
                    penalty = piece_value * (0.05 if defended else hang_scale)
                    score -= penalty if is_red else -penalty

        return score

    def evaluate_king_safety(self, player):
        """评估王的安全性。P3-A: 读 _cb。"""
        cdef int i, j, dr, dc, nr, nc, king_row, king_col
        cdef int defenders = 0, advance, v
        cdef signed char king_code = 1 if player == 'red' else -1
        cdef bint want_red = (player == 'red')
        cdef bint found = False
        safety_score = 0

        # 找到王的位置
        king_row = king_col = -1
        for i in range(10):
            for j in range(9):
                if self._cb[i][j] == king_code:
                    king_row = i
                    king_col = j
                    found = True
                    break
            if found:
                break

        if not found:
            return 0

        # 统计王周围的己方棋子（保护者）
        defenders = 0
        for dr in [-1, 0, 1]:
            for dc in [-1, 0, 1]:
                if dr == 0 and dc == 0:
                    continue
                nr, nc = king_row + dr, king_col + dc
                if 0 <= nr < 10 and 0 <= nc < 9:
                    v = self._cb[nr][nc]
                    if v != 0 and ((want_red and v > 0) or ((not want_red) and v < 0)):
                        defenders += 1

        safety_score += defenders * 15

        # 将帅越靠本方底线越安全。defenders*15 随将帅前移虚高(前方士象进入邻格),
        # 曾诱发引擎为加分无故"上将"暴露主帅。按离本方底线行数扣分抵消该假收益。
        # 红底线 row0, 黑底线 row9。
        advance = king_row if player == 'red' else (9 - king_row)
        safety_score -= advance * 20

        # 被将军的 -200 静态惩罚已移除：将军应由搜索层将死判定/quiescence 应将处理，
        # 静态评估重复罚分会使叶子分数在"被将/未被将"间跳变误导搜索，且多一次 is_in_check
        # 开销。开关供 A/B 对照。
        if self.use_king_check_penalty and self.is_in_check(player):
            safety_score -= 200

        return safety_score

    def evaluate_center_control(self, attack_maps=None):
        """评估中心和关键位置的控制。

        旧实现只查 row4/5 × col3/4/5 六个格子的"占据", 但中局这些格子
        占用率仅约 6%, 导致该项几乎恒为 0、不提供任何信息。
        改为统计双方"攻击到"河界中路格子的数量(控制), 复用同一份 attack map,
        不增加叶子开销。开关关闭时保留旧行为供 A/B 对照。
        """
        cdef int row, col, v, sidx
        cdef bint bm = False
        cdef unsigned long long rlo = 0, rhi = 0, blo = 0, bhi = 0
        score = 0
        river_rows = [4, 5]
        center_cols = [3, 4, 5]

        if not self.use_control_eval:
            for row in river_rows:
                for col in center_cols:
                    v = self._cb[row][col]
                    if v != 0:
                        score += 5 if v > 0 else -5
            return score

        if attack_maps is None:
            attack_maps = self._build_attack_maps()
        if len(attack_maps) == 4:
            bm = True
            rlo, rhi, blo, bhi = attack_maps
        else:
            red_attacks, black_attacks = attack_maps

        for row in river_rows:
            for col in center_cols:
                sidx = row * 9 + col
                if bm:
                    if _atk_has(rlo, rhi, sidx):
                        score += 3
                    if _atk_has(blo, bhi, sidx):
                        score -= 3
                else:
                    if (row, col) in red_attacks:
                        score += 3
                    if (row, col) in black_attacks:
                        score -= 3
                # 己方棋子实际占据中路再加一点, 但比值小, 避免重复位置表
                v = self._cb[row][col]
                if v != 0:
                    score += 2 if v > 0 else -2

        return score

    def evaluate_rook_positioning(self):
        """评估车的位置 - EVALINC: 读增量列计数，O(9)。"""
        cdef int col
        score = 0
        for col in range(9):
            if self._rook_col[0][col]:
                if not self._pawn_col[0][col] and not self._pawn_col[1][col]:
                    score += 25 * self._rook_col[0][col]
                elif not self._pawn_col[0][col]:
                    score += 15 * self._rook_col[0][col]
            if self._rook_col[1][col]:
                if not self._pawn_col[0][col] and not self._pawn_col[1][col]:
                    score -= 25 * self._rook_col[1][col]
                elif not self._pawn_col[1][col]:
                    score -= 15 * self._rook_col[1][col]
        return score

    def evaluate_connected_rooks(self):
        """评估双车联通 - EVALINC: 读车位置表 + 行/列占用掩码。"""
        cdef int ci, s1, s2, r1, r2, c1, c2, lo, hi, mask
        cdef bint connected
        score = 0
        for ci in range(2):
            if self._n_rook[ci] != 2:
                continue
            s1 = self._rook_sq[ci][0]
            s2 = self._rook_sq[ci][1]
            r1 = s1 // 9
            c1 = s1 - r1 * 9
            r2 = s2 // 9
            c2 = s2 - r2 * 9
            connected = False
            if r1 == r2:
                lo = c1 if c1 < c2 else c2
                hi = c2 if c1 < c2 else c1
                mask = 0 if hi - lo <= 1 else ((1 << (hi - lo - 1)) - 1) << (lo + 1)
                connected = (self._RO[r1] & mask) == 0
            elif c1 == c2:
                lo = r1 if r1 < r2 else r2
                hi = r2 if r1 < r2 else r1
                mask = 0 if hi - lo <= 1 else ((1 << (hi - lo - 1)) - 1) << (lo + 1)
                connected = (self._CO[c1] & mask) == 0
            if connected:
                score += 30 if ci == 0 else -30
        return score

    def evaluate_passed_pawns(self):
        """评估通路兵（过河后无阻挡的兵）"""
        cdef int row, col, check_col, check_row, v
        cdef bint is_passed
        score = 0

        for row in range(10):
            for col in range(9):
                v = self._cb[row][col]

                if v == 7:  # 红兵
                    # 检查是否过河
                    if row >= 5:
                        # 检查前方及两侧是否有黑兵阻挡
                        is_passed = True
                        for check_col in [col - 1, col, col + 1]:
                            if 0 <= check_col < 9:
                                for check_row in range(row + 1, 10):
                                    if self._cb[check_row][check_col] == -7:
                                        is_passed = False
                                        break
                            if not is_passed:
                                break

                        if is_passed:
                            # 越深入越值钱
                            bonus = 15 + (row - 5) * 5
                            score += bonus

                elif v == -7:  # 黑兵
                    # 检查是否过河
                    if row <= 4:
                        # 检查前方及两侧是否有红兵阻挡
                        is_passed = True
                        for check_col in [col - 1, col, col + 1]:
                            if 0 <= check_col < 9:
                                for check_row in range(0, row):
                                    if self._cb[check_row][check_col] == 7:
                                        is_passed = False
                                        break
                            if not is_passed:
                                break

                        if is_passed:
                            # 越深入越值钱
                            bonus = 15 + (4 - row) * 5
                            score -= bonus

        return score

    def evaluate_piece_coordination(self):
        """评估子力配合 - EVALINC: 读马/炮位置表。"""
        cdef int ci, h, c, sh, sc, hr, hc, sr, cc
        score = 0
        for ci in range(2):
            for h in range(self._n_horse[ci]):
                sh = self._horse_sq[ci][h]
                hr = sh // 9
                hc = sh - hr * 9
                for c in range(self._n_cannon[ci]):
                    sc = self._cannon_sq[ci][c]
                    sr = sc // 9
                    cc = sc - sr * 9
                    if abs(hr - sr) + abs(hc - cc) <= 3:
                        score += 10 if ci == 0 else -10
        return score

    def evaluate_pawn_structure(self):
        """评估兵型结构 - EVALINC: 读每列兵数，O(9)。"""
        cdef int col, rp, bp
        cdef bint has_neighbor
        score = 0
        for col in range(9):
            rp = self._pawn_col[0][col]
            bp = self._pawn_col[1][col]
            if rp >= 2:
                score -= 15 * (rp - 1)
            if bp >= 2:
                score += 15 * (bp - 1)
        for col in range(9):
            rp = self._pawn_col[0][col]
            bp = self._pawn_col[1][col]
            if rp > 0:
                has_neighbor = ((col > 0 and self._pawn_col[0][col - 1] > 0) or
                                (col < 8 and self._pawn_col[0][col + 1] > 0))
                if not has_neighbor:
                    score -= 8 * rp
            if bp > 0:
                has_neighbor = ((col > 0 and self._pawn_col[1][col - 1] > 0) or
                                (col < 8 and self._pawn_col[1][col + 1] > 0))
                if not has_neighbor:
                    score += 8 * bp
        return score

    def get_piece_values(self):
        """棋子价值表（P0: 模块级常量，避免每节点重建 dict）"""
        return _PIECE_VALUES

    def get_position_value(self, piece, row, col):
        """获取棋子的位置价值"""
        position_tables = self.get_position_tables()
        piece_type = piece.upper()

        if piece_type in position_tables:
            table = position_tables[piece_type]
            if piece.isupper():  # 红方
                return table[row][col]
            else:  # 黑方
                # 黑方位置表是红方的垂直镜像（不镜像列，因为棋盘左右对称）
                return table[9 - row][col]

        return 0

    def get_position_tables(self):
        """返回所有棋子的位置价值表（模块级缓存，避免每次重建）"""
        global _POSITION_TABLES_CACHE
        if _POSITION_TABLES_CACHE is None:
            _POSITION_TABLES_CACHE = {
                'P': self.get_pawn_position_table(),
                'H': self.get_knight_position_table(),
                'C': self.get_cannon_position_table(),
                'R': self.get_rook_position_table(),
                'A': self.get_advisor_position_table(),
                'B': self.get_bishop_position_table(),
                'K': self.get_king_position_table()
            }
        return _POSITION_TABLES_CACHE

    def get_pawn_position_table(self):
        """兵/卒的位置价值表（改进版）"""
        # 红兵位置价值 - 鼓励过河和推进，但要更渐进
        return [
            [0, 0, 0, 0, 0, 0, 0, 0, 0],  # 起始行（不应该在这里）
            [0, 0, 0, 0, 0, 0, 0, 0, 0],
            [0, 0, 0, 0, 0, 0, 0, 0, 0],
            [5, 0, 5, 0, 8, 0, 5, 0, 5],   # 起始位置，中兵稍好
            [8, 0, 10, 0, 15, 0, 10, 0, 8],  # 过河前一步
            [12, 0, 15, 0, 20, 0, 15, 0, 12],  # 刚过河（重要）
            [15, 5, 18, 10, 25, 10, 18, 5, 15],  # 过河后，侧翼兵也有价值
            [18, 10, 22, 15, 28, 15, 22, 10, 18],  # 深入敌阵
            [20, 12, 25, 18, 30, 18, 25, 12, 20],  # 非常威胁
            [22, 15, 28, 20, 35, 20, 28, 15, 22]   # 九宫前，极度危险
        ]

    def get_knight_position_table(self):
        """马的位置价值表（改进版）"""
        # 马在中心和河界区域价值更高，边路较差
        return [
            [-20, -10, -5, -5, -5, -5, -5, -10, -20],  # 底线，马脚受限
            [-10, 0, 5, 8, 8, 8, 5, 0, -10],
            [-5, 5, 10, 12, 12, 12, 10, 5, -5],
            [-5, 8, 12, 15, 15, 15, 12, 8, -5],  # 河界前，很好的位置
            [-5, 10, 15, 18, 18, 18, 15, 10, -5],  # 河界，最佳位置
            [-5, 10, 15, 18, 18, 18, 15, 10, -5],  # 河界，最佳位置
            [-5, 8, 12, 15, 15, 15, 12, 8, -5],
            [-5, 5, 8, 10, 10, 10, 8, 5, -5],
            [-10, 0, 5, 5, 5, 5, 5, 0, -10],
            [-20, -10, -5, -5, -5, -5, -5, -10, -20]
        ]

    def get_cannon_position_table(self):
        """炮的位置价值表（改进版）"""
        # 炮在河界和对方阵地价值更高，中路炮更有威胁
        return [
            [0, 0, 2, 3, 3, 3, 2, 0, 0],    # 底线，不太理想
            [0, 2, 5, 6, 6, 6, 5, 2, 0],    # 第二线，稍好
            [2, 5, 8, 10, 10, 10, 8, 5, 2],   # 炮二平五位置
            [5, 8, 10, 12, 12, 12, 10, 8, 5],  # 接近河界
            [8, 10, 12, 15, 15, 15, 12, 10, 8],  # 河界，巡河炮位置
            [8, 10, 12, 15, 15, 15, 12, 10, 8],  # 过河，很好的位置
            [5, 8, 10, 12, 12, 12, 10, 8, 5],   # 敌阵，威胁性强
            [3, 5, 8, 10, 10, 10, 8, 5, 3],    # 深入敌阵
            [0, 3, 5, 6, 6, 6, 5, 3, 0],      # 接近底线
            [0, 0, 3, 5, 5, 5, 3, 0, 0]       # 敌方底线
        ]

    def get_rook_position_table(self):
        """车的位置价值表（改进版）"""
        # 车在敌方阵地和第七线价值最高
        return [
            [0, 0, 2, 3, 3, 3, 2, 0, 0],      # 底线
            [3, 5, 6, 8, 8, 8, 6, 5, 3],      # 第二线，较活跃
            [3, 5, 6, 8, 8, 8, 6, 5, 3],
            [5, 6, 8, 10, 10, 10, 8, 6, 5],
            [5, 8, 10, 12, 12, 12, 10, 8, 5],   # 河界
            [8, 10, 12, 15, 15, 15, 12, 10, 8],  # 过河
            [10, 12, 15, 18, 18, 18, 15, 12, 10], # 敌阵
            [15, 18, 20, 22, 22, 22, 20, 18, 15], # 第七线，非常强
            [15, 18, 20, 22, 22, 22, 20, 18, 15], # 接近底线
            [10, 12, 15, 18, 18, 18, 15, 12, 10]  # 敌方底线
        ]

    def get_advisor_position_table(self):
        """仕/士的位置价值表 (红方视角: 九宫在 row 0-2)"""
        # 士在九宫中心价值更高
        return [
            [0, 0, 0, 10, 0, 10, 0, 0, 0],
            [0, 0, 0, 0, 15, 0, 0, 0, 0],
            [0, 0, 0, 10, 0, 10, 0, 0, 0],
            [0, 0, 0, 0, 0, 0, 0, 0, 0],
            [0, 0, 0, 0, 0, 0, 0, 0, 0],
            [0, 0, 0, 0, 0, 0, 0, 0, 0],
            [0, 0, 0, 0, 0, 0, 0, 0, 0],
            [0, 0, 0, 0, 0, 0, 0, 0, 0],
            [0, 0, 0, 0, 0, 0, 0, 0, 0],
            [0, 0, 0, 0, 0, 0, 0, 0, 0]
        ]

    def get_bishop_position_table(self):
        """相/象的位置价值表 (红方视角: 己方阵地 row 0-4)"""
        # 象在己方阵地价值稳定
        return [
            [0, 0, 5, 0, 0, 0, 5, 0, 0],
            [0, 0, 0, 0, 0, 0, 0, 0, 0],
            [5, 0, 0, 0, 10, 0, 0, 0, 5],
            [0, 0, 0, 0, 0, 0, 0, 0, 0],
            [0, 0, 5, 0, 0, 0, 5, 0, 0],
            [0, 0, 0, 0, 0, 0, 0, 0, 0],
            [0, 0, 0, 0, 0, 0, 0, 0, 0],
            [0, 0, 0, 0, 0, 0, 0, 0, 0],
            [0, 0, 0, 0, 0, 0, 0, 0, 0],
            [0, 0, 0, 0, 0, 0, 0, 0, 0]
        ]

    def get_king_position_table(self):
        """将/帅的位置价值表 (红方视角: 九宫在 row 0-2)。

        将帅越靠底线越安全: row0(本方底线)>row1>row2。
        切勿让 row1 高于 row0, 否则引擎会为加分无故'上将'暴露主帅。
        """
        return [
            [0, 0, 0, 10, 15, 10, 0, 0, 0],
            [0, 0, 0, 5, 10, 5, 0, 0, 0],
            [0, 0, 0, 0, 5, 0, 0, 0, 0],
            [0, 0, 0, 0, 0, 0, 0, 0, 0],
            [0, 0, 0, 0, 0, 0, 0, 0, 0],
            [0, 0, 0, 0, 0, 0, 0, 0, 0],
            [0, 0, 0, 0, 0, 0, 0, 0, 0],
            [0, 0, 0, 0, 0, 0, 0, 0, 0],
            [0, 0, 0, 0, 0, 0, 0, 0, 0],
            [0, 0, 0, 0, 0, 0, 0, 0, 0]
        ]

    # ===== R5: C 级 make/undo（搜索热路径）=====
    # 语义与公开 make_move(track_check=False)/undo_move 对所有搜索依赖状态
    # （_cb/_BB/_RO/_CO/将帅缓存/_mat_pst/eval 簿记/_zobrist_key/position_history/
    # _pos_count/current_player）逐位一致；跳过 board list-of-lists、move/check/halfmove
    # 历史 tuple、last_move 与 is_in_check 调用（搜索不读这些，公开 API 自行维护）。
    # 返回被吃子 code（0='.'，红 1..7 / 黑 -1..-7）。
    cdef signed char _make_move_c(self, int sr, int sc, int er, int ec) except *:
        cdef signed char mv, cap
        cdef int s0, s1, ci
        cdef unsigned long long k
        mv = self._cb[sr][sc]
        cap = self._cb[er][ec]
        s0 = sr * 9 + sc
        s1 = er * 9 + ec
        # R6: C 级簿记（不跨 Python dict/list；公开路径平行双写保持两侧一致）
        if self._ph_len < 8192:
            self._ph[self._ph_len] = self._zkey_c
            self._ph_len += 1
        self._rep_inc_c(self._zkey_c)
        # M2c / EVALINC 增量（预写状态，与公开版同序）
        self._mat_pst_score -= _piece_contrib(mv, sr, sc)
        self._mat_pst_score -= _piece_contrib(cap, er, ec)
        self._mat_pst_score += _piece_contrib(mv, er, ec)
        _eval_del_piece(self, mv, s0)
        if cap != 0:
            _eval_del_piece(self, cap, s1)
        _eval_add_piece(self, mv, s1)
        # Zobrist 增量（code 索引表：无 str 查表、无重复 boxing）
        k = self._zkey_c
        k ^= _ZB[_zbi(mv)][s0]
        k ^= _ZB[8][s0]
        k ^= _ZB[_zbi(cap)][s1]
        k ^= _ZB[_zbi(mv)][s1]
        k ^= self.ZOBRIST_SIDE
        self._zkey_c = k
        self._zobrist_key = <object>k  # R6: TT 键为 Python int，属性保持同步
        # _cb / occupancy / 位棋盘 / 将帅缓存（与公开版逐位一致）
        self._cb[er][ec] = mv
        self._cb[sr][sc] = 0
        ci = 0 if mv > 0 else 1
        _bb_clear(self._BB[ci], s0)
        _bb_set(self._BB[ci], s1)
        if cap != 0:
            _bb_clear(self._BB[1 - ci], s1)
        self._RO[sr] &= ~(1 << sc)
        self._CO[sc] &= ~(1 << sr)
        self._RO[er] |= 1 << ec
        self._CO[ec] |= 1 << er
        if mv == 1:
            self._KR = er; self._KC = ec
        elif mv == -1:
            self._BR = er; self._BC = ec
        if cap == 1:
            self._KR = -1; self._KC = -1
        elif cap == -1:
            self._BR = -1; self._BC = -1
        self.current_player = 'black' if self.current_player == 'red' else 'red'
        return cap

    cdef void _undo_move_c(self, int sr, int sc, int er, int ec, signed char cap) except *:
        cdef signed char mv
        cdef int s0, s1, ci
        cdef unsigned long long k
        mv = self._cb[er][ec]
        s0 = sr * 9 + sc
        s1 = er * 9 + ec
        _eval_del_piece(self, mv, s1)
        _eval_add_piece(self, mv, s0)
        if cap != 0:
            _eval_add_piece(self, cap, s1)
        self._mat_pst_score -= _piece_contrib(mv, er, ec)
        self._mat_pst_score += _piece_contrib(mv, sr, sc)
        self._mat_pst_score += _piece_contrib(cap, er, ec)
        self._cb[sr][sc] = mv
        self._cb[er][ec] = cap
        ci = 0 if mv > 0 else 1
        _bb_clear(self._BB[ci], s1)
        _bb_set(self._BB[ci], s0)
        if cap != 0:
            _bb_set(self._BB[1 - ci], s1)
        if cap == 0:
            self._RO[er] &= ~(1 << ec)
            self._CO[ec] &= ~(1 << er)
        else:
            self._RO[er] |= 1 << ec
            self._CO[ec] |= 1 << er
        self._RO[sr] |= 1 << sc
        self._CO[sc] |= 1 << sr
        if mv == 1:
            self._KR = sr; self._KC = sc
        elif mv == -1:
            self._BR = sr; self._BC = sc
        if cap == 1:
            self._KR = er; self._KC = ec
        elif cap == -1:
            self._BR = er; self._BC = ec
        self.current_player = 'black' if self.current_player == 'red' else 'red'
        # R6: C 级簿记（不跨 Python dict/list）
        if self._ph_len > 0:
            self._ph_len -= 1
            k = self._ph[self._ph_len]
            self._zkey_c = k
            self._zobrist_key = <object>k
            self._rep_dec_c(k)

    cpdef make_move(self, start_row, start_col, end_row, end_col, track_check=True):
        """执行走法。track_check=False 时将军信息记 None（搜索热路径跳过 is_in_check 提速）。"""
        cdef int sr = start_row, sc = start_col, er = end_row, ec = end_col
        cdef bint tracked = track_check
        cdef int s0 = sr * 9 + sc, s1 = er * 9 + ec, ci
        cdef signed char mv = self._cb[sr][sc], cap_code = self._cb[er][ec]
        # 注意：key 必须是 Python int（无符号 64 位语义）。zobrist 含超过 2^63 的值，
        # 声明成 C long long 会变负数，与 recalc_zobrist 的 Python int 不一致。
        # 记录走法前的zobrist key用于重复检测
        zobrist_key = self.get_zobrist_key()
        self.position_history.append(zobrist_key)
        # R3: O(1) 重复计数镜像（count 语义与 list.append 同步）
        self._pos_count[zobrist_key] = self._pos_count.get(zobrist_key, 0) + 1
        # R6: C 侧双写（与 dict/list 严格一致；搜索热路径读 C 侧）
        if self._ph_len < 8192:
            self._ph[self._ph_len] = <unsigned long long>zobrist_key
            self._ph_len += 1
        self._rep_inc_c(<unsigned long long>zobrist_key)

        mover = self.current_player  # 走子方（切换前）
        moving_piece = self.board[sr][sc]
        captured_piece = self.board[er][ec]
        # M2c: material+PST 增量（此时 _cb 尚未改写：起点=移动子、终点=被吃子）
        self._mat_pst_score -= _piece_contrib(self._cb[sr][sc], sr, sc)
        self._mat_pst_score -= _piece_contrib(self._cb[er][ec], er, ec)
        self._mat_pst_score += _piece_contrib(self._cb[sr][sc], er, ec)
        # EVALINC: piece column/list bookkeeping (O(1), same pre-write state)
        _eval_del_piece(self, mv, s0)
        if cap_code != 0:
            _eval_del_piece(self, cap_code, s1)
        _eval_add_piece(self, mv, s1)
        # Zobrist 增量：起点移除 moving_piece、终点移除 captured_piece、
        # 终点放入 moving_piece、切换走子方。空格表项会自动抵消。
        zt = self.zobrist_table
        key = zobrist_key
        key ^= zt[moving_piece][sr][sc]
        key ^= zt['.'][sr][sc]  # 起点变空格
        key ^= zt[captured_piece][er][ec]
        key ^= zt[moving_piece][er][ec]
        key ^= self.ZOBRIST_SIDE
        self._zobrist_key = key
        self._zkey_c = <unsigned long long>key  # R6: 同步 C 侧
        self.board[er][ec] = self.board[sr][sc]
        self.board[sr][sc] = '.'
        # P3-A: 同步 _cb 镜像（Zobrist 本批不动）
        self._cb[er][ec] = mv
        self._cb[sr][sc] = 0
        # M2b: O(1) 增量 occupancy / 位棋盘 / 将帅位置（替代每步重扫 9+10 格）
        ci = 0 if mv > 0 else 1
        _bb_clear(self._BB[ci], s0)
        _bb_set(self._BB[ci], s1)
        if captured_piece != '.':
            _bb_clear(self._BB[1 - ci], s1)
        self._RO[sr] &= ~(1 << sc)
        self._CO[sc] &= ~(1 << sr)
        self._RO[er] |= 1 << ec
        self._CO[ec] |= 1 << er
        if mv == 1:
            self._KR = er; self._KC = ec
        elif mv == -1:
            self._BR = er; self._BC = ec
        # 被吃的是将/帅时清掉其缓存（原版重新扫描 _cb 会找不到）。
        if cap_code == 1:
            self._KR = -1; self._KC = -1
        elif cap_code == -1:
            self._BR = -1; self._BC = -1

        # 自然限着计数：吃子或兵/卒前进会重置，否则累加。保存旧值供撤销回退。
        self.halfmove_history.append(self.halfmove_clock)
        if captured_piece != '.' or moving_piece in ('P', 'p'):
            self.halfmove_clock = 0
        else:
            self.halfmove_clock += 1

        self.move_history.append((sr, sc, er, ec, captured_piece))
        self.current_player = 'black' if self.current_player == 'red' else 'red'
        self.last_move = (sr, sc, er, ec)  # 记录最后一次移动

        # 记录本步是否将军对方；搜索热路径用占位 None 跳过昂贵的 is_in_check
        gave_check = self.is_in_check(self.current_player) if tracked else None
        self.check_history.append((mover, gave_check))

        return captured_piece

    cpdef undo_move(self, start_row, start_col, end_row, end_col, captured_piece):
        """撤销走法"""
        self.resigned_loser = None  # 悔棋撤销认输
        cdef int sr = start_row, sc = start_col, er = end_row, ec = end_col
        cdef int s0 = sr * 9 + sc, s1 = er * 9 + ec, ci
        cdef signed char mvv = self._cb[er][ec]
        cdef char ch
        self.board[sr][sc] = self.board[er][ec]
        self.board[er][ec] = captured_piece
        # P3-A: 同步 _cb 镜像回退（captured_piece 为被吃子 str 或 '.'）
        ch = <char>ord(captured_piece)
        # EVALINC: reverse piece bookkeeping (mvv still at s1)
        _eval_del_piece(self, mvv, s1)
        _eval_add_piece(self, mvv, s0)
        if captured_piece != '.':
            _eval_add_piece(self, _pc(ch), s1)
        # M2c: 逆向增量（此刻 _cb[er][ec] 仍是移动子）
        self._mat_pst_score -= _piece_contrib(self._cb[er][ec], er, ec)
        self._mat_pst_score += _piece_contrib(self._cb[er][ec], sr, sc)
        self._mat_pst_score += _piece_contrib(_pc(ch), er, ec)
        self._cb[sr][sc] = mvv
        self._cb[er][ec] = _pc(ch)
        # M2b: O(1) 回退增量状态
        ci = 0 if mvv > 0 else 1
        _bb_clear(self._BB[ci], s1)
        _bb_set(self._BB[ci], s0)
        if captured_piece != '.':
            _bb_set(self._BB[1 - ci], s1)
        # 吃子回退后终点仍有被吃子占位，occupancy 位必须保留/恢复。
        if captured_piece == '.':
            self._RO[er] &= ~(1 << ec)
            self._CO[ec] &= ~(1 << er)
        else:
            self._RO[er] |= 1 << ec
            self._CO[ec] |= 1 << er
        self._RO[sr] |= 1 << sc
        self._CO[sc] |= 1 << sr
        if mvv == 1:
            self._KR = sr; self._KC = sc
        elif mvv == -1:
            self._BR = sr; self._BC = sc
        if captured_piece == 'K':
            self._KR = er; self._KC = ec
        elif captured_piece == 'k':
            self._BR = er; self._BC = ec
        self.move_history.pop()
        self.current_player = 'black' if self.current_player == 'red' else 'red'

        # 回退自然限着计数
        if self.halfmove_history:
            self.halfmove_clock = self.halfmove_history.pop()

        # 移除位置历史，同时恢复走子前的 Zobrist（position_history 存的就是走子前 key）
        if self.position_history:
            self._zobrist_key = self.position_history.pop()
            # R3: 镜像同步回退（pop 出的即 make 时前缀的 key）
            c = self._pos_count.get(self._zobrist_key, 0)
            if c <= 1:
                self._pos_count.pop(self._zobrist_key, None)
            else:
                self._pos_count[self._zobrist_key] = c - 1
            # R6: C 侧双写（与 dict/list 严格一致）
            if self._ph_len > 0:
                self._ph_len -= 1
            self._rep_dec_c(<unsigned long long>self._zobrist_key)
        self._zkey_c = <unsigned long long>self._zobrist_key  # R6: 同步 C 侧
        # 回退长将检测历史
        if self.check_history:
            self.check_history.pop()

        # 更新last_move为上一次移动
        if self.move_history:
            last_move = self.move_history[-1]
            self.last_move = (last_move[0], last_move[1], last_move[2], last_move[3])
        else:
            self.last_move = None

    def resign(self, player):
        """认输：player（'red'/'black'）认输，对方判胜。终局；悔棋可撤销。"""
        self.resigned_loser = player

    def is_game_over(self):
        """与 winner 口径一致（winner 非 None 即终局）。天天象棋：单方长将超限仅当困毙才终局。"""
        return self.winner is not None

    def is_checkmate(self, player):
        """检查是否被将死"""
        moves = self.get_all_legal_moves(player)
        return len(moves) == 0

    @property
    def game_over(self):
        """终局状态：由当前局面实时推导，避免与落子/悔棋不同步。"""
        return self.is_game_over()

    @property
    def winner(self):
        """胜负和：认输 > 长将(互长将判和 / 单方长将超限困毙判负) > 将死/困毙 > 重复/自然限着和棋。

        天天象棋：单方长将超限是"禁招"（强制变招）而非直接判负，仅当该方无合法
        变招（困毙）才判负；互长将判和；长将进行中(未超限)不判和、继续。
        """
        if self.resigned_loser is not None:
            return 'black' if self.resigned_loser == 'red' else 'red'
        st = self._longcheck_state()
        if st == 'mutual':
            return 'draw'  # 互长将 → 判和
        if st in ('red', 'black'):
            if self.current_player == st \
                    and len(self._lc_filter(self.get_all_legal_moves(st), st)) == 0:
                return 'black' if st == 'red' else 'red'  # 禁招无着可走 → 困毙判负
            return None
        if st == 'ongoing':
            return None  # 长将进行中未超限，继续（抑制重复判和）
        if self.is_checkmate('red'):
            return 'black'
        if self.is_checkmate('black'):
            return 'red'
        if self.is_draw_by_repetition(3) or self.is_draw_by_60_moves():
            return 'draw'
        return None

    def is_draw_by_repetition(self, threshold=3):
        """同一局面出现 threshold 次判和（position_history 记录走子前的局面）。"""
        if not self.position_history:
            return False
        current = self.get_zobrist_key()
        count = self.position_history.count(current)
        # 当前局面尚未记入历史，故出现次数 +1
        return count + 1 >= threshold

    def is_draw_by_60_moves(self):
        """自然限着判和：连续 natural_limit_plies 半回合无吃子且无兵/卒前进。"""
        return self.halfmove_clock >= self.natural_limit_plies

    def _longcheck_state(self):
        """天天象棋长将判定（替代旧"长将判负"，对齐天天象棋棋规）。

        返回：
        - None         未构成长将（任一方在重复区域内并非"步步将军"）
        - 'ongoing'    单方长将进行中、将军次数未超上限（继续，不判和/不判负）
        - 'mutual'     双方互长将 → 判和
        - 'red'/'black'  该方单方长将且将军次数超上限 → 禁招（强制变招）

        规则：长将该方在重复区域内每一步都将军对方；上限按将军子力数
        （一子 6 / 两子 12 / 三子及以上 18 回合）。将军过程中出现吃子会改变
        局面、打破重复，计数随之归零（由重复检测隐式处理，无需显式重置）。
        """
        if len(self.position_history) < 4 or len(self.check_history) < 4:
            return None
        current = self.get_zobrist_key()
        positions = [i for i, k in enumerate(self.position_history) if k == current]
        if len(positions) < 2:
            return None
        first_idx = positions[0]
        if len(self.check_history) - first_idx < 2:
            return None

        def _info(side):
            idxs = [i for i in range(first_idx, len(self.check_history))
                    if self.check_history[i][0] == side]
            if len(idxs) < 2:
                return False, 0
            if not all(self.check_history[i][1] for i in idxs):
                return False, 0  # 并非每步都将军 → 非长将
            return True, len(idxs)

        red_perp, red_n = _info('red')
        blk_perp, blk_n = _info('black')
        if red_perp and blk_perp:
            return 'mutual'  # 互长将 → 判和
        if red_perp and not blk_perp:
            limit = 6 * min(self._count_checking_pieces('red', first_idx), 3)
            return 'red' if red_n > limit else 'ongoing'
        if blk_perp and not red_perp:
            limit = 6 * min(self._count_checking_pieces('black', first_idx), 3)
            return 'black' if blk_n > limit else 'ongoing'
        return None

    def _count_checking_pieces(self, side, first_idx):
        """统计该方长将动用的不同子力数。用连通分量把"振荡往返的同一子"计 1。"""
        nodes = {}
        moves = []
        for i in range(first_idx, len(self.check_history)):
            if self.check_history[i][0] == side and self.check_history[i][1]:
                s = (self.move_history[i][0], self.move_history[i][1])
                e = (self.move_history[i][2], self.move_history[i][3])
                moves.append((s, e))
                nodes.setdefault(s, s)
                nodes.setdefault(e, e)

        def find(x):
            while nodes[x] != x:
                nodes[x] = nodes[nodes[x]]
                x = nodes[x]
            return x
        for s, e in moves:
            rs, re_ = find(s), find(e)
            if rs != re_:
                nodes[re_] = rs
        return len({find(s) for s, e in moves})

    def _lc_filter(self, moves, player=None):
        """天天象棋"禁招"：剔除会回到当前长将循环已见局面的续将着法（tuple 版）。"""
        if player is None:
            player = self.current_player
        if player != self.current_player or self._longcheck_state() != player:
            return moves
        current = self.get_zobrist_key()
        positions = [i for i, k in enumerate(self.position_history) if k == current]
        first_idx = positions[0]
        cycle_keys = set(self.position_history[first_idx:])
        cycle_keys.add(current)
        kept = []
        for mv in moves:
            cap = self.make_move(mv[0], mv[1], mv[2], mv[3], track_check=False)
            k = self.get_zobrist_key()
            self.undo_move(mv[0], mv[1], mv[2], mv[3], cap)
            if k not in cycle_keys:
                kept.append(mv)
        return kept

    def _lc_filter_packed(self, moves):
        """天天象棋"禁招"：打包 int 版（供 AI 根走法 _legal_moves_packed 用）。"""
        if self._longcheck_state() != self.current_player:
            return moves
        current = self.get_zobrist_key()
        positions = [i for i, k in enumerate(self.position_history) if k == current]
        first_idx = positions[0]
        cycle_keys = set(self.position_history[first_idx:])
        cycle_keys.add(current)
        kept = []
        for m in moves:
            sr, sc, er, ec = _mv2t(m)
            cap = self.make_move(sr, sc, er, ec, track_check=False)
            k = self.get_zobrist_key()
            self.undo_move(sr, sc, er, ec, cap)
            if k not in cycle_keys:
                kept.append(m)
        return kept

    def get_long_check_loser(self):
        """（兼容旧接口）长将导致的判负方。

        天天象棋口径下方长将不再直接判负，而是"禁招"（强制变招）；仅当该方无
        合法变招（困毙）时才判负，故多数情况返回 None；互长将（判和）也返回
        None（和棋由 winner 处理）。
        """
        st = self._longcheck_state()
        if st in ('red', 'black') and self.current_player == st \
                and len(self._lc_filter(self.get_all_legal_moves(st), st)) == 0:
            return st
        return None

    def handle_command(self, command):
        """处理命令行输入"""
        parts = command.strip().split()
        if not parts:
            return False

        cmd = parts[0].lower()

        if cmd in ['quit', 'exit']:
            return True

        elif cmd == 'restart':
            self.__init__()
            print("游戏已重新开始")

        elif cmd == 'save' and len(parts) > 1:
            self.save_game(parts[1])

        elif cmd == 'load' and len(parts) > 1:
            self.load_game(parts[1])

        elif cmd == 'mode' and len(parts) > 1:
            if parts[1] in ['chinese', 'english']:
                self.display_mode = parts[1]
                print(f"显示模式已切换为: {parts[1]}")
            else:
                print("无效的显示模式")

        elif cmd == 'eval':
            score = self.evaluate_board()
            print(f"当前局面评估: {score}")

        elif cmd == 'moves':
            moves = self.get_all_legal_moves()
            print(f"合法走法数量: {len(moves)}")
            for i, move in enumerate(moves[:10]):  # 只显示前10个
                print(f"{i + 1}: {move}")
            if len(moves) > 10:
                print("...")

        elif cmd == 'ai':
            if len(parts) > 1:
                if parts[1] == 'on':
                    self.ai_enabled = True
                    print("AI已启用")
                elif parts[1] == 'off':
                    self.ai_enabled = False
                    print("AI已禁用")
                elif len(parts) > 2 and parts[1] == 'vs' and parts[2] == 'ai':
                    self.ai_vs_ai_mode()
                else:
                    print("无效AI命令，用法: ai on|off|vs ai")

        elif cmd == 'depth' and len(parts) > 1:
            try:
                self.search_depth = int(parts[1])
                print(f"AI搜索深度设置为: {self.search_depth}")
            except ValueError:
                print("无效的深度值")

        elif cmd == 'time' and len(parts) > 1:
            try:
                self.thinking_time = float(parts[1])
                print(f"AI思考时间设置为: {self.thinking_time}秒")
            except ValueError:
                print("无效的时间值")

        elif cmd == 'cache':
            if len(parts) > 1:
                if parts[1] == 'on':
                    self.use_cache = True
                    print("置换表缓存已启用")
                elif parts[1] == 'off':
                    self.use_cache = False
                    self.transposition_table.clear()
                    print("置换表缓存已禁用")

        elif cmd == 'book':
            if not OPENING_BOOK_AVAILABLE:
                print("开局库不可用（opening_book.py未找到）")
            elif len(parts) > 1:
                if parts[1] == 'on':
                    self.use_opening_book = True
                    print("开局库已启用")
                elif parts[1] == 'off':
                    self.use_opening_book = False
                    print("开局库已禁用")
                elif parts[1] == 'show':
                    self.show_opening_book_moves()
            else:
                status = "启用" if self.use_opening_book else "禁用"
                print(f"开局库状态: {status}")

        elif cmd == 'help':
            self.show_help()

        else:
            # 尝试解析为走法
            try:
                if len(parts) == 4:
                    start_row, start_col, end_row, end_col = map(int, parts)
                    if self.make_human_move(start_row, start_col, end_row, end_col):
                        return False
                    else:
                        print("无效的走法")
                else:
                    print("无效命令")
            except ValueError:
                print("无效命令")

        return False

    def make_human_move(self, start_row, start_col, end_row, end_col):
        """执行人类玩家的走法"""
        # 验证走法合法性 + 天天象棋长将"禁招"（仅对轮到走子的超限方生效）
        moves = self._lc_filter(self.get_all_legal_moves())
        if (start_row, start_col, end_row, end_col) in moves:
            self.make_move(start_row, start_col, end_row, end_col)
            return True
        return False

    def ai_vs_ai_mode(self):
        """AI对战AI模式"""
        print("开始AI对战AI模式")
        max_moves = 200  # 防止无限循环

        for move_count in range(max_moves):
            if self.is_game_over():
                break

            print(f"\n--- 第{move_count + 1}回合 ---")
            self.display_board()

            ai_move = self.iterative_deepening_search()
            if ai_move:
                start_row, start_col, end_row, end_col = ai_move
                self.make_move(start_row, start_col, end_row, end_col)
                print(f"AI走法: {start_row} {start_col} {end_row} {end_col}")
            else:
                print("无合法走法，游戏结束")
                break

            # time.sleep(1)  # 暂停一下便于观察

        self.display_board()
        if self.is_checkmate('red'):
            print("黑方胜利!")
        elif self.is_checkmate('black'):
            print("红方胜利!")
        else:
            print("和棋或达到最大回合数")

    def save_game(self, filename):
        """保存游戏"""
        try:
            with open(filename, 'wb') as f:
                game_data = {
                    'board': self.board,
                    'current_player': self.current_player,
                    'move_history': self.move_history,
                    'last_move': self.last_move,
                    'ai_enabled': self.ai_enabled,
                    'search_depth': self.search_depth,
                    'thinking_time': self.thinking_time,
                    'use_cache': self.use_cache,
                    'display_mode': self.display_mode
                }
                pickle.dump(game_data, f)
            print(f"游戏已保存到: {filename}")
        except Exception as e:
            print(f"保存失败: {e}")

    def load_game(self, filename):
        """加载游戏"""
        try:
            with open(filename, 'rb') as f:
                game_data = pickle.load(f)
                self.board = game_data['board']
                self.current_player = game_data['current_player']
                self.move_history = game_data['move_history']
                self.last_move = game_data.get('last_move')
                self.ai_enabled = game_data.get('ai_enabled', True)
                self.search_depth = game_data.get('search_depth', 3)
                self.thinking_time = game_data.get('thinking_time', 5.0)
                self.use_cache = game_data.get('use_cache', True)
                self.display_mode = game_data.get('display_mode', 'chinese')
                self.recalc_zobrist()
            print(f"游戏已从 {filename} 加载")
        except Exception as e:
            print(f"加载失败: {e}")

    def show_help(self):
        """显示帮助信息"""
        help_text = """
游戏控制:
  restart        - 重新开始游戏
  quit/exit      - 退出游戏
  save <file>    - 保存游戏
  load <file>    - 加载游戏

显示控制:
  mode chinese   - 中文显示模式
  mode english   - 英文显示模式
  eval           - 显示当前评估值
  moves          - 显示所有合法走法

AI控制:
  ai on/off      - 开启/关闭AI对战
  ai vs ai       - AI对战AI模式
  depth <n>      - 设置AI搜索深度
  time <秒>      - 设置AI思考时间
  cache on/off   - 开启/关闭置换表缓存
  book on/off    - 开启/关闭开局库
  book show      - 显示当前可用的开局库走法

走法输入:
  <起始行> <起始列> <目标行> <目标列>
  示例: 7 1 0 1

帮助:
  help           - 显示此帮助信息
        """
        print(help_text)

    def show_opening_book_moves(self):
        """显示当前局面的开局库走法"""
        if not self.opening_book:
            print("开局库不可用")
            return

        if len(self.move_history) >= 10:
            print("已超出开局库范围（前10步）")
            return

        # Determine position key based on move history
        position_key = None
        if len(self.move_history) == 0:
            position_key = "start"
        elif len(self.move_history) == 1:
            last_move = self.move_history[0]
            # Check if red played central cannon
            if last_move[2] == 5 and last_move[3] in [1, 7]:
                position_key = "after_red_central_cannon_right"
        elif len(self.move_history) == 2:
            # Check if black played screen horse
            black_move = self.move_history[1]
            if black_move[0] == 9 and black_move[2] == 7:
                position_key = "after_black_screen_horse"

        if position_key:
            moves = self.opening_book.get_all_book_moves(position_key)
            if moves:
                print("\n📚 可用的开局库走法:")
                for move_info in moves:
                    print(f"  {move_info['name']}: {move_info['move']} (权重: {move_info['weight']})")
            else:
                print("该局面不在开局库中")
        else:
            print("该局面不在开局库中")

    def play(self):
        """主游戏循环"""
        print("欢迎来到命令行中国象棋AI!")
        print("输入 'help' 查看可用命令")

        while True:
            self.display_board()

            if self.is_game_over():
                if self.is_checkmate('red'):
                    print("黑方胜利!")
                else:
                    print("红方胜利!")
                break

            if self.current_player == 'red' or not self.ai_enabled:
                # 人类玩家回合
                command = input("\n请输入命令或走法: ")
                if self.handle_command(command):
                    break
            else:
                # AI回合
                print("AI思考中...")
                ai_move = self.iterative_deepening_search()
                if ai_move:
                    start_row, start_col, end_row, end_col = ai_move
                    self.make_move(start_row, start_col, end_row, end_col)
                    print(f"AI走法: {start_row} {start_col} {end_row} {end_col}")
                else:
                    print("AI无法找到合法走法")
                    break


if __name__ == "__main__":
    game = ChineseChess()
    game.play()