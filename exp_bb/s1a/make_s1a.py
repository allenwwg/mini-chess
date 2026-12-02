"""Generate S1a base/opt .pyx from the FROZEN production pyx (read-only source).

S1a scope: fixed Move struct + C-array move table in order_moves only.
No change to TT / Zobrist / board / eval / search semantics.
Writes ONLY exp_bb/s1a/mini_chess_cy_s1a_base.pyx and
exp_bb/s1a/mini_chess_cy_s1a.pyx.
"""
import os
import shutil

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
SRC = os.path.join(ROOT, 'mini_chess_cy.pyx')          # frozen: c3f37f0f
BASE = os.path.join(HERE, 'mini_chess_cy_s1a_base.pyx')
OPT = os.path.join(HERE, 'mini_chess_cy_s1a.pyx')

STRUCT = '''# S1a: fixed C move representation (semantics-neutral; no board/TT/Zobrist/eval change)
cdef struct Move:
    int sr
    int sc
    int er
    int ec


'''

OLD_ORDER = '''    def order_moves(self, moves, ply=0, tt_move=None):
        """走法排序：使用TT move、MVV-LVA、Killer moves和History heuristic"""
        cdef int sr, sc, er, ec, sv, tv
        cdef int ply_i = ply
        # score 含 attacker_value/100 的浮点运算，保持 Python 数值语义
        scored_moves = []
        piece_values = self.get_piece_values()

        for move in moves:
            score = 0

            # TT move (transposition table) gets highest priority
            if tt_move and move == tt_move:
                score = 1000000  # Extremely high score to ensure it's tried first
            else:
                sr, sc, er, ec = move
                sv = self._cb[sr][sc]
                tv = self._cb[er][ec]
                if sv < 0: sv = -sv
                if tv < 0: tv = -tv

                # 1. 吃子走法优先 - MVV-LVA。P3-A: 读 _cb, 价值查 _PV 数组
                if tv != 0:
                    victim_value = _PV[tv]
                    attacker_value = _PV[sv]
                    # 优先吃价值高的棋子，用价值低的棋子吃
                    score += 10000 + victim_value - attacker_value / 100

                # 2. Killer moves - 非吃子但导致剪枝的走法
                else:
                    if ply_i < self.max_ply:
                        if move == self.killer_moves[ply_i][0]:
                            score += 9000  # 第一个killer move
                        elif move == self.killer_moves[ply_i][1]:
                            score += 8000  # 第二个killer move

                    # 3. History heuristic - 历史上表现好的走法
                    move_key = (sr, sc, er, ec)
                    if move_key in self.history_table:
                        score += self.history_table[move_key]

            scored_moves.append((score, move))

        # 按分数降序排序
        scored_moves.sort(key=lambda x: x[0], reverse=True)
        return [move for _, move in scored_moves]
'''

NEW_ORDER = '''    def order_moves(self, moves, ply=0, tt_move=None):
        """S1a: fixed Move struct + C-array move table.
        Score formula and tie order are byte-identical to the base build.
        """
        cdef int sr, sc_, er, ec, sv, tv
        cdef int ply_i = ply
        cdef int n = 0, i, j
        cdef Move mb[512]
        cdef double sb[512]
        cdef Move ktmp
        cdef double stmp

        for move in moves:
            sr, sc_, er, ec = move
            mb[n].sr = sr
            mb[n].sc = sc_
            mb[n].er = er
            mb[n].ec = ec
            score = 0

            # TT move (transposition table) gets highest priority
            if tt_move and move == tt_move:
                score = 1000000
            else:
                sv = self._cb[sr][sc_]
                tv = self._cb[er][ec]
                if sv < 0: sv = -sv
                if tv < 0: tv = -tv

                # 1. MVV-LVA: same Python float arithmetic as the base build
                if tv != 0:
                    victim_value = _PV[tv]
                    attacker_value = _PV[sv]
                    score += 10000 + victim_value - attacker_value / 100

                # 2. Killer / 3. History
                else:
                    if ply_i < self.max_ply:
                        if move == self.killer_moves[ply_i][0]:
                            score += 9000
                        elif move == self.killer_moves[ply_i][1]:
                            score += 8000
                    move_key = (sr, sc_, er, ec)
                    if move_key in self.history_table:
                        score += self.history_table[move_key]

            sb[n] = score
            n += 1

        # Stable insertion sort, descending: identical to list.sort(reverse=True)
        for i in range(1, n):
            ktmp = mb[i]
            stmp = sb[i]
            j = i - 1
            while j >= 0 and sb[j] < stmp:
                mb[j + 1] = mb[j]
                sb[j + 1] = sb[j]
                j -= 1
            mb[j + 1] = ktmp
            sb[j + 1] = stmp

        return [(mb[k].sr, mb[k].sc, mb[k].er, mb[k].ec) for k in range(n)]
'''

with open(SRC, 'r', encoding='utf-8') as fh:
    text = fh.read()

anchor = '_ANSI_RE = re.compile('
assert text.count(anchor) == 1, 'struct anchor not unique'
assert text.count(OLD_ORDER) == 1, 'order_moves block not unique'

opt = text.replace(anchor, STRUCT + anchor, 1).replace(OLD_ORDER, NEW_ORDER, 1)
shutil.copyfile(SRC, BASE)
with open(OPT, 'w', encoding='utf-8', newline='\n') as fh:
    fh.write(opt)
print('WROTE %s' % BASE)
print('WROTE %s' % OPT)
print('SRC sha8 unchanged on disk; base is byte copy of source, opt has S1a order_moves only')
