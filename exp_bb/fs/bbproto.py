"""Bitboard feasibility prototype (informal spike, NOT S2).

Adapted from tools/_diag_bitboard.py. Per-call bitboard construction from the
string board is intentional: this measures the prototype as written, without
incremental state. No production module is imported or modified.
"""
N = 9
ROWS = 10
BIT = [1 << s for s in range(90)]


def build_rays():
    rays = [[0] * 90 for _ in range(4)]
    for sq in range(90):
        r, c = divmod(sq, N)
        for rr in range(r - 1, -1, -1):
            rays[0][sq] |= BIT[rr * N + c]
        for rr in range(r + 1, ROWS):
            rays[1][sq] |= BIT[rr * N + c]
        for cc in range(c - 1, -1, -1):
            rays[2][sq] |= BIT[r * N + cc]
        for cc in range(c + 1, N):
            rays[3][sq] |= BIT[r * N + cc]
    return rays


RAYS = build_rays()
KNIGHT = [[] for _ in range(90)]
BISHOP = [[] for _ in range(90)]
for _sq in range(90):
    _r, _c = divmod(_sq, N)
    for _dr, _dc, _lr, _lc in ((-2, -1, -1, 0), (-2, 1, -1, 0),
                              (-1, -2, 0, -1), (-1, 2, 0, 1),
                              (1, -2, 0, -1), (1, 2, 0, 1),
                              (2, -1, 1, 0), (2, 1, 1, 0)):
        _nr, _nc = _r + _dr, _c + _dc
        _lr, _lc = _r + _lr, _c + _lc
        if 0 <= _nr < ROWS and 0 <= _nc < N and 0 <= _lr < ROWS and 0 <= _lc < N:
            KNIGHT[_sq].append((_nr * N + _nc, _lr * N + _lc))
    for _dr, _dc in ((-2, -2), (-2, 2), (2, -2), (2, 2)):
        _nr, _nc = _r + _dr, _c + _dc
        _er, _ec = _r + _dr // 2, _c + _dc // 2
        if 0 <= _nr < ROWS and 0 <= _nc < N:
            BISHOP[_sq].append((_nr * N + _nc, _er * N + _ec))

PAWN_ATT = {}
STEP_ATT = {}
for _color in ('red', 'black'):
    _letter = 'P' if _color == 'red' else 'p'
    for _sq in range(90):
        _r, _c = divmod(_sq, N)
        _m = 0
        if _color == 'red':
            if _r + 1 < ROWS:
                _m |= BIT[(_r + 1) * N + _c]
            if _r >= 5:
                if _c + 1 < N:
                    _m |= BIT[_r * N + _c + 1]
                if _c - 1 >= 0:
                    _m |= BIT[_r * N + _c - 1]
        else:
            if _r - 1 >= 0:
                _m |= BIT[(_r - 1) * N + _c]
            if _r <= 4:
                if _c + 1 < N:
                    _m |= BIT[_r * N + _c + 1]
                if _c - 1 >= 0:
                    _m |= BIT[_r * N + _c - 1]
        PAWN_ATT[(_letter, _sq)] = _m
    for _letter in (('A', 'K') if _color == 'red' else ('a', 'k')):
        for _sq in range(90):
            _r, _c = divmod(_sq, N)
            _m = 0
            _lo, _hi = (0, 2) if _color == 'red' else (7, 9)
            _dirs = ((0, 1), (1, 0), (0, -1), (-1, 0)) if _letter.upper() == 'K' \
                else ((-1, -1), (-1, 1), (1, -1), (1, 1))
            for _dr, _dc in _dirs:
                _nr, _nc = _r + _dr, _c + _dc
                if _lo <= _nr <= _hi and 3 <= _nc <= 5:
                    _m |= BIT[_nr * N + _nc]
            STEP_ATT[(_letter, _sq)] = _m


def bits(bb):
    while bb:
        low = bb & -bb
        yield low.bit_length() - 1
        bb ^= low


def build_bbs(g):
    occ = 0
    bbs = {}
    for i in range(ROWS):
        base = i * N
        for j in range(N):
            p = g.board[i][j]
            if p != '.':
                b = BIT[base + j]
                occ |= b
                bbs[p] = bbs.get(p, 0) | b
    return occ, bbs


def bb_is_under_attack(g, row, col, player):
    """Exact semantics copy of tools/_diag_bitboard.py:133-225."""
    sq = row * N + col
    opponent = 'black' if player == 'red' else 'red'
    occ = 0
    bbs = {}
    for i in range(ROWS):
        base = i * N
        for j in range(N):
            p = g.board[i][j]
            if p != '.':
                b = BIT[base + j]
                occ |= b
                bbs[p] = bbs.get(p, 0) | b
    other = 'k' if player == 'red' else 'K'
    ok = bbs.get(other, 0)
    if ok:
        osq = (ok & -ok).bit_length() - 1
        if osq % N == col:
            lo, hi = min(sq, osq) // N + 1, max(sq, osq) // N
            if all(not ((occ >> (r * N + col)) & 1) for r in range(lo, hi)):
                return True
    tgt = g.board[row][col]
    if tgt != '.' and ((opponent == 'red' and tgt.isupper()) or
                       (opponent == 'black' and tgt.islower())):
        return False
    rook_ch = 'R' if opponent == 'red' else 'r'
    cannon_ch = 'C' if opponent == 'red' else 'c'
    for ch, is_cannon in ((rook_ch, False), (cannon_ch, True)):
        for ps in bits(bbs.get(ch, 0)):
            for d in range(4):
                ray = RAYS[d][ps]
                blk = ray & occ
                if not blk:
                    if ray & BIT[sq]:
                        return True
                    continue
                if d == 0 or d == 2:
                    far = blk.bit_length() - 1
                    if not is_cannon:
                        near_part = ray & ~((1 << far) - 1)
                    else:
                        near_part = ray & ~((1 << (far + 1)) - 1)
                        beyond = ray & ((1 << far) - 1) & occ
                        if beyond and BIT[beyond.bit_length() - 1] & BIT[sq]:
                            return True
                    if near_part & BIT[sq]:
                        return True
                else:
                    near = (blk & -blk).bit_length() - 1
                    if not is_cannon:
                        near_part = ray & ((1 << (near + 1)) - 1)
                    else:
                        near_part = ray & ((1 << near) - 1)
                        beyond = ray & ~((1 << (near + 1)) - 1) & occ
                        if beyond:
                            second = (beyond & -beyond).bit_length() - 1
                            if BIT[second] & BIT[sq]:
                                return True
                    if near_part & BIT[sq]:
                        return True
    knight_ch = 'H' if opponent == 'red' else 'h'
    for ps in bits(bbs.get(knight_ch, 0)):
        for tgt_sq, leg_sq in KNIGHT[ps]:
            if (occ >> leg_sq) & 1:
                continue
            if tgt_sq == sq:
                return True
    bishop_ch = 'B' if opponent == 'red' else 'b'
    for ps in bits(bbs.get(bishop_ch, 0)):
        for tgt_sq, eye_sq in BISHOP[ps]:
            if (occ >> eye_sq) & 1:
                continue
            if tgt_sq == sq:
                return True
    pawn_ch = 'P' if opponent == 'red' else 'p'
    for ps in bits(bbs.get(pawn_ch, 0)):
        if PAWN_ATT[(pawn_ch, ps)] & BIT[sq]:
            return True
    for ch in (('A', 'K') if opponent == 'red' else ('a', 'k')):
        for ps in bits(bbs.get(ch, 0)):
            if STEP_ATT[(ch, ps)] & BIT[sq]:
                return True
    return False


def bb_in_check(g, player):
    king = 'K' if player == 'red' else 'k'
    for i in range(ROWS):
        for j in range(N):
            if g.board[i][j] == king:
                return bb_is_under_attack(g, i, j, player)
    return False


def bb_piece_moves(g, row, col):
    """Bitboard attack-set prototype for one piece; returns (sr,sc,er,ec) tuples."""
    p = g.board[row][col]
    if p == '.':
        return []
    sq = row * N + col
    occ, bbs = build_bbs(g)
    own = 0
    for ch, bb in bbs.items():
        if (ch.isupper() and p.isupper()) or (ch.islower() and p.islower()):
            own |= bb
    u = p.upper()
    targets = 0
    if u == 'R':
        for d in range(4):
            ray = RAYS[d][sq]
            blk = ray & occ
            if not blk:
                targets |= ray
                continue
            if d in (0, 2):
                far = blk.bit_length() - 1
                targets |= ray & ~((1 << far) - 1)
            else:
                near = (blk & -blk).bit_length() - 1
                targets |= ray & ((1 << (near + 1)) - 1)
    elif u == 'C':
        for d in range(4):
            ray = RAYS[d][sq]
            blk = ray & occ
            if not blk:
                targets |= ray
                continue
            if d in (0, 2):
                far = blk.bit_length() - 1
                targets |= ray & ~((1 << (far + 1)) - 1)
                beyond = ray & ((1 << far) - 1) & occ
                if beyond:
                    targets |= BIT[beyond.bit_length() - 1]
            else:
                near = (blk & -blk).bit_length() - 1
                targets |= ray & ((1 << near) - 1)
                beyond = ray & ~((1 << (near + 1)) - 1) & occ
                if beyond:
                    second = (beyond & -beyond).bit_length() - 1
                    targets |= BIT[second]
    elif u == 'H':
        for tgt_sq, leg_sq in KNIGHT[sq]:
            if not ((occ >> leg_sq) & 1):
                targets |= BIT[tgt_sq]
    elif u == 'B':
        for tgt_sq, eye_sq in BISHOP[sq]:
            if not ((occ >> eye_sq) & 1):
                targets |= BIT[tgt_sq]
    elif u == 'P':
        targets = PAWN_ATT[(p, sq)]
    else:
        targets = STEP_ATT.get((p, sq), 0)
    targets &= ~own
    out = []
    for s in bits(targets):
        er, ec = s // N, s % N
        if u == 'K' and g.kings_face_each_other_after_move(row, col, er, ec):
            continue
        out.append((row, col, er, ec))
    return out
