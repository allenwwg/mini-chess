"""古谱/大师对局路线库（独立于竞技开局库，默认不参与搜索）。

数据来源格式统一的“路线”（lines）：每条路线是一串 ICCS/UCI 着法，
配套 source/name/result/tags 元信息。ICCS 与引擎 UCI 坐标完全一致：
    'h2e2' -> engine (2, 7, 2, 4) = 炮二平五
    'b2e2' -> engine (2, 1, 2, 4) = 炮八平五

与 pro_opening_book 的区别：
  - pro_book 是 Eleeye BOOK.DAT 统计出来的竞技开局库，默认启用；
  - ClassicBook 是“按谱走棋”的路线库，默认关闭，需 `book classic on` 显式启用；
  - 两者共用同一套坐标约定，但互不污染。
"""

import json
import os
import re
import sys
from collections import defaultdict

if hasattr(sys.stdout, 'reconfigure'):
    try:
        sys.stdout.reconfigure(errors='replace')
    except (ValueError, OSError):
        pass

try:
    from pro_opening_book import ProOpeningBook
    engine_to_uci = ProOpeningBook.engine_to_uci
    uci_to_engine = ProOpeningBook.uci_to_engine
except ImportError:  # pragma: no cover - pro_opening_book 始终随项目提供
    def engine_to_uci(move):
        sr, sc, er, ec = move[:4]
        return f"{chr(ord('a') + sc)}{sr}{chr(ord('a') + ec)}{er}"

    def uci_to_engine(uci):
        return (int(uci[1]), ord(uci[0].lower()) - ord('a'),
                int(uci[3]), ord(uci[2].lower()) - ord('a'))


_SRNG = __import__('random').SystemRandom()
_ICCS_RE = re.compile(r'[a-i][0-9][a-i][0-9]')
_VALID_ICCS_RE = re.compile(r'^[a-i][0-9][a-i][0-9]$')

# 引擎初始局面（row 0 = 红方底线，row-major 90 字符），用于识别非初始起始局面
INITIAL_BOARD = [
    list('RHBAKABHR'),
    list('.........'),
    list('.C.....C.'),
    list('P.P.P.P.P'),
    list('.........'),
    list('.........'),
    list('p.p.p.p.p'),
    list('.c.....c.'),
    list('.........'),
    list('rhbakabhr'),
]
INITIAL_FLAT = ''.join(''.join(r) for r in INITIAL_BOARD)


def board_key(board):
    """棋盘 -> 90 字符位置键（row-major）。"""
    return ''.join(''.join(row) for row in board)


def parse_iccs(text):
    """从任意文本中抽取 ICCS 着法串（可空格分隔也可连写）。"""
    out = []
    for m in _ICCS_RE.findall(str(text).lower()):
        if 0 <= int(m[1]) <= 9 and 0 <= int(m[3]) <= 9:
            out.append(m)
    return out


def is_iccs(value):
    """判断单个字符串是否为合法 ICCS 着法（行号 0-9）。"""
    if not isinstance(value, str) or not _VALID_ICCS_RE.match(value.strip().lower()):
        return False
    v = value.strip().lower()
    return 0 <= int(v[1]) <= 9 and 0 <= int(v[3]) <= 9


class ClassicBook:
    """古谱/大师路线库：按着法前缀索引，可按权重随机取谱中着法。"""

    DEFAULT_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                'data', 'classic_book.json')

    # 与 ProOpeningBook 相同的公开接口，便于调用方无差别使用
    engine_to_uci = staticmethod(engine_to_uci)
    uci_to_engine = staticmethod(uci_to_engine)

    def __init__(self, path=None):
        self.path = path or self.DEFAULT_PATH
        self.meta = {}
        self.lines = []
        self.by_id = {}
        self.index = defaultdict(list)
        # 位置键索引：仅收录带非初始 start 的路线（残局/排局），
        # 供从自定义局面开局时按棋盘位置查谱
        self.pos_index = defaultdict(list)
        self.loaded = False
        self._load()

    # ---------- 载入/保存 ----------

    def _load(self):
        if not os.path.exists(self.path):
            print(f"[classic_book] 路线库文件不存在: {self.path}")
            return
        try:
            with open(self.path, encoding='utf-8') as f:
                raw = json.load(f)
            if isinstance(raw, dict):
                self.meta = raw.get('meta', {})
                lines = raw.get('lines', [])
            elif isinstance(raw, list):
                lines = raw
            else:
                raise ValueError('顶层必须是对象或数组')
            for item in lines:
                if isinstance(item, dict) and item.get('moves'):
                    self._append(item)
            self.loaded = bool(self.lines)
            if self.loaded:
                print(f"[classic_book] 已加载 {len(self.lines)} 条路线 "
                      f"({len(self.index)} 个局面)")
        except Exception as exc:
            print(f"[classic_book] 加载失败: {exc}")
            self.meta, self.lines, self.by_id = {}, [], {}
            self.index, self.pos_index = defaultdict(list), defaultdict(list)
            self.loaded = False

    @staticmethod
    def _norm_moves(moves):
        out = []
        for m in moves:
            if isinstance(m, (tuple, list)):
                m = engine_to_uci(m)
            if is_iccs(m):
                out.append(m.strip().lower())
        return out

    def _append(self, item):
        line = dict(item)
        line['moves'] = self._norm_moves(line.get('moves', []))
        if not line['moves']:
            return
        line.setdefault('id', f"L{len(self.lines) + 1:04d}")
        line.setdefault('source', '')
        line.setdefault('name', '')
        line.setdefault('result', '')
        line.setdefault('tags', {})
        try:
            line['weight'] = max(1, int(line.get('weight', 1)))
        except (TypeError, ValueError):
            line['weight'] = 1
        self.lines.append(line)
        self.by_id[line['id']] = line
        for ply, uci in enumerate(line['moves']):
            key = ' '.join(line['moves'][:ply])
            self.index[key].append({
                'uci': uci,
                'move': uci_to_engine(uci),
                'line_id': line['id'],
                'source': line['source'],
                'name': line['name'],
                'result': line['result'],
                'ply': ply,
                'weight': line['weight'],
            })
        # 非初始起始局面（残局/排局）：按位置键额外建索引。
        # 着法导入时已逐手验证合法，这里只需纯棋盘推演。
        start = line.get('start')
        if start and start != INITIAL_FLAT and len(start) == 90:
            board = [list(start[r * 9:(r + 1) * 9]) for r in range(10)]
            flat = start
            for ply, uci in enumerate(line['moves']):
                self.pos_index[flat].append({
                    'uci': uci,
                    'move': uci_to_engine(uci),
                    'line_id': line['id'],
                    'source': line['source'],
                    'name': line['name'],
                    'result': line['result'],
                    'ply': ply,
                    'weight': line['weight'],
                })
                sr, sc, er, ec = uci_to_engine(uci)
                board[er][ec] = board[sr][sc]
                board[sr][sc] = '.'
                flat = ''.join(''.join(row) for row in board)

    def add_line(self, source, name, moves, result='', tags=None, weight=1,
                 line_id=None, start=None):
        """新增一条路线并重建索引；返回路线 id。

        start: 可选起始局面（90 字符 row-major），缺省为初始局面。
        """
        item = {'source': source, 'name': name, 'moves': self._norm_moves(moves),
                'result': result, 'tags': tags or {}, 'weight': weight}
        if start:
            item['start'] = start
        if line_id:
            item['id'] = line_id
        self.lines.append(item)
        self._rebuild()
        return item.get('id', f"L{len(self.lines):04d}")

    def _rebuild(self):
        self.by_id = {}
        self.index = defaultdict(list)
        self.pos_index = defaultdict(list)
        lines = self.lines
        self.lines = []
        for item in lines:
            self._append(item)
        self.loaded = bool(self.lines)

    def save(self, path=None):
        path = path or self.path
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        payload = {'meta': dict(self.meta, version=1), 'lines': self.lines}
        with open(path, 'w', encoding='utf-8') as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
        return path

    # ---------- 查询 ----------

    @staticmethod
    def _key(move_history):
        if not move_history:
            return ''
        parts = []
        for m in move_history:
            if isinstance(m, (tuple, list)):
                # 引擎 move_history 元素可能是 5/6 元组（含 captured/check），只取前 4 位
                parts.append(engine_to_uci(m[:4]))
            else:
                parts.append(str(m).strip().lower())
        return ' '.join(parts)

    def get_candidates(self, move_history):
        """返回当前局面所有谱着条目 [(entry), ...]，按权重降序。"""
        raw = self.index.get(self._key(move_history), [])
        return sorted(raw, key=lambda e: (-e['weight'], e['line_id'], e['ply']))

    def pick_book_move(self, move_history, legal_moves=None):
        """按权重随机选一谱着；legal_moves 给定时只取合法着法。

        返回 (engine_move, info) 或 (None, None)。
        """
        candidates = self.get_candidates(move_history)
        if not candidates:
            return None, None
        if legal_moves is not None:
            legal = set(tuple(m[:4]) if isinstance(m, (tuple, list)) else m
                        for m in legal_moves)
            candidates = [e for e in candidates if e['move'] in legal]
            if not candidates:
                return None, None
        total = sum(e['weight'] for e in candidates)
        r = _SRNG.randint(1, total) if total > 0 else 1
        acc = 0
        chosen = candidates[-1]
        for e in candidates:
            acc += e['weight']
            if r <= acc:
                chosen = e
                break
        label = chosen['name'] or chosen['source'] or 'line'
        info = f"{chosen['uci']}({chosen['source']}/{label} w={chosen['weight']})"
        return chosen['move'], info

    def get_candidates_by_board(self, board):
        """按当前棋盘位置（而非走法历史）查谱着，用于自定义起始局面。"""
        raw = self.pos_index.get(board_key(board), [])
        return sorted(raw, key=lambda e: (-e['weight'], e['line_id'], e['ply']))

    def pick_by_board(self, board, legal_moves=None):
        """按棋盘位置取谱着；接口与 pick_book_move 一致。"""
        candidates = self.get_candidates_by_board(board)
        if not candidates:
            return None, None
        if legal_moves is not None:
            legal = set(tuple(m[:4]) if isinstance(m, (tuple, list)) else m
                        for m in legal_moves)
            candidates = [e for e in candidates if e['move'] in legal]
            if not candidates:
                return None, None
        total = sum(e['weight'] for e in candidates)
        r = _SRNG.randint(1, total) if total > 0 else 1
        acc = 0
        chosen = candidates[-1]
        for e in candidates:
            acc += e['weight']
            if r <= acc:
                chosen = e
                break
        label = chosen['name'] or chosen['source'] or 'line'
        info = f"{chosen['uci']}({chosen['source']}/{label} w={chosen['weight']})"
        return chosen['move'], info

    def get_line(self, line_id):
        return self.by_id.get(line_id)

    def get_stats(self):
        sources = defaultdict(int)
        for line in self.lines:
            sources[line.get('source', '')] += 1
        return {
            'loaded': self.loaded,
            'path': self.path,
            'lines': len(self.lines),
            'positions': len(self.index),
            'variations': sum(len(v) for v in self.index.values()),
            'endgame_lines': sum(1 for l in self.lines
                                 if l.get('start', INITIAL_FLAT) != INITIAL_FLAT),
            'endgame_positions': len(self.pos_index),
            'max_ply': max((len(l['moves']) for l in self.lines), default=0),
            'sources': dict(sources),
        }


if __name__ == '__main__':
    b = ClassicBook()
    print(b.get_stats())
    for hist in ([], [(2, 1, 2, 4)], [(2, 1, 2, 4), (9, 1, 7, 2)]):
        c = b.get_candidates(hist)
        print(hist, '->', [(e['uci'], e['source'], e['name']) for e in c[:4]])
