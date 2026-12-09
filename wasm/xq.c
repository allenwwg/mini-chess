/* Standalone Xiangqi engine for WebAssembly.
 * Rule semantics follow mini_chess.py (the reference implementation).
 * Board: 10x9 flat array, +1..+7 = red K A B R H C P, -1..-7 = black.
 * Move: uint16 packed sr | sc<<4 | er<<8 | ec<<12 (0xffff = none).
 * No libc: freestanding wasm32 build via `zig cc -target wasm32-freestanding`.
 */
#include <stdint.h>

typedef int8_t i8;
typedef uint8_t u8;
typedef uint16_t u16;
typedef uint32_t u32;
typedef uint64_t u64;
typedef int16_t i16;
typedef int32_t i32;

__attribute__((import_module("env"), import_name("now_ms")))
extern double now_ms(void);

#define INF 1000000
#define MATE 100000
#define MAX_HIST 1024
#define TT_BITS 16
#define TT_SIZE (1u << TT_BITS)
#define MAX_PLY 64
#define MAX_MOVES 160

static const int PVAL[8] = {0, 10000, 200, 200, 500, 300, 300, 100};
static const int DD[4][2] = {{0, 1}, {1, 0}, {0, -1}, {-1, 0}};
static const int KN[8][2] = {{-2,-1},{-2,1},{-1,-2},{-1,2},{1,-2},{1,2},{2,-1},{2,1}};
static const int BP[4][2] = {{-2,-2},{-2,2},{2,-2},{2,2}};
static const int AD[4][2] = {{-1,-1},{-1,1},{1,-1},{1,1}};

typedef struct {
    u64 key;
    i32 val;
    i16 depth;
    u8 flag;   /* 0 exact, 1 lower, 2 upper */
    u8 pad;
    u16 move;
} TTEntry;

typedef struct {
    i8 b[90];
    i8 side;          /* 1 red, -1 black */
    u8 kr, kc, br, bc;
    u64 z;
    u64 zh[MAX_HIST];
    u8 ch_side[MAX_HIST];
    u8 ch_gave[MAX_HIST];
    u16 mh[MAX_HIST];
    i8 caph[MAX_HIST];
    u16 hm[MAX_HIST];
    int hlen;
    int halfmove;
    int resigned;     /* 0 none, 1 red, 2 black */
    u64 nodes;
    u16 killer[MAX_PLY][2];
    i32 hist[15][90];
    TTEntry tt[TT_SIZE];
    i32 st_nodes, st_depth, st_ms, st_nps, st_score;
} XQ;

static XQ G;
static u8 SCRATCH[4096];
static u64 Z[15][90];
static u64 ZSIDE;
static u64 zseed = 42;
static u64 deadline;
static int timed_out;

static u64 rnd64(void) {
    zseed ^= zseed << 13;
    zseed ^= zseed >> 7;
    zseed ^= zseed << 17;
    return zseed;
}

static void zobrist_init(void) {
    int p, i;
    for (p = -7; p <= 7; p++)
        for (i = 0; i < 90; i++)
            Z[p + 7][i] = rnd64();
    ZSIDE = rnd64();
}

static int iabs(int x) { return x < 0 ? -x : x; }
static int in_board(int r, int c) { return r >= 0 && r < 10 && c >= 0 && c < 9; }
static i8 make_move(XQ *g, u16 mv, int track);
static int lc_filter_moves(XQ *g, u16 *in, int n, u16 *out);
static void undo_move(XQ *g, u16 mv, i8 cap);

static char pchar(i8 p) {
    if (p == 0) return '.';
    if (p > 0) return "KABRHCP"[p - 1];
    return "kabrhcp"[-p - 1];
}

static void board_to(XQ *g, u8 *out) {
    int i;
    for (i = 0; i < 90; i++) out[i] = (u8)pchar(g->b[i]);
}

static void find_kings(XQ *g) {
    int i;
    g->kr = g->kc = g->br = g->bc = 255;
    for (i = 0; i < 90; i++) {
        if (g->b[i] == 1) { g->kr = (u8)(i / 9); g->kc = (u8)(i % 9); }
        else if (g->b[i] == -1) { g->br = (u8)(i / 9); g->bc = (u8)(i % 9); }
    }
}

static void zrecalc(XQ *g) {
    int i;
    g->z = 0;
    for (i = 0; i < 90; i++)
        if (g->b[i]) g->z ^= Z[g->b[i] + 7][i];
    if (g->side == -1) g->z ^= ZSIDE;
}

static void clear_tt(XQ *g) {
    int i;
    for (i = 0; i < TT_SIZE; i++) { g->tt[i].key = 0; g->tt[i].depth = 0; }
    for (i = 0; i < MAX_PLY; i++) { g->killer[i][0] = 0; g->killer[i][1] = 0; }
    for (i = 0; i < 15; i++) { int j; for (j = 0; j < 90; j++) g->hist[i][j] = 0; }
}

__attribute__((export_name("xq_scratch")))
int xq_scratch(void) { return (int)SCRATCH; }

__attribute__((export_name("xq_reset")))
void xq_reset(void) {
    static const i8 init[10][9] = {
        { 4, 5, 3, 2, 1, 2, 3, 5, 4},
        { 0, 0, 0, 0, 0, 0, 0, 0, 0},
        { 0, 6, 0, 0, 0, 0, 0, 6, 0},
        { 7, 0, 7, 0, 7, 0, 7, 0, 7},
        { 0, 0, 0, 0, 0, 0, 0, 0, 0},
        { 0, 0, 0, 0, 0, 0, 0, 0, 0},
        {-7, 0,-7, 0,-7, 0,-7, 0,-7},
        { 0,-6, 0, 0, 0, 0, 0,-6, 0},
        { 0, 0, 0, 0, 0, 0, 0, 0, 0},
        {-4,-5,-3,-2,-1,-2,-3,-5,-4}
    };
    int r, c;
    if (!Z[7][0]) zobrist_init();
    for (r = 0; r < 10; r++)
        for (c = 0; c < 9; c++) G.b[r * 9 + c] = init[r][c];
    G.side = 1;
    G.hlen = 0;
    G.halfmove = 0;
    G.resigned = 0;
    G.nodes = 0;
    G.st_nodes = G.st_depth = G.st_ms = G.st_nps = G.st_score = 0;
    find_kings(&G);
    zrecalc(&G);
    clear_tt(&G);
}

/* ---------- attack detection (reverse probing, matches mini_chess.py) ---------- */

static int is_attacked(XQ *g, int tr, int tc, int by) {
    int d, r, c, sr, sc, screen, i;
    i8 p;

    /* flying king */
    sr = (by == 1) ? g->kr : g->br;
    sc = (by == 1) ? g->kc : g->bc;
    if (sr < 10 && sc == tc) {
        int lo = sr < tr ? sr : tr, hi = sr < tr ? tr : sr;
        int clear = 1;
        for (i = lo + 1; i < hi; i++)
            if (g->b[i * 9 + tc]) { clear = 0; break; }
        if (clear) return 1;
    }

    /* rook / cannon rays: first piece = rook or screen, second = cannon */
    for (d = 0; d < 4; d++) {
        r = tr + DD[d][0]; c = tc + DD[d][1]; screen = 0;
        while (in_board(r, c)) {
            p = g->b[r * 9 + c];
            if (p) {
                if (!screen) {
                    if (p == by * 4) return 1;
                    screen = 1;
                } else {
                    if (p == by * 6) return 1;
                    break;
                }
            }
            r += DD[d][0]; c += DD[d][1];
        }
    }

    /* knight: 8 possible source squares, leg adjacent to the knight */
    for (d = 0; d < 8; d++) {
        sr = tr + KN[d][0]; sc = tc + KN[d][1];
        if (!in_board(sr, sc) || g->b[sr * 9 + sc] != by * 5) continue;
        if (iabs(KN[d][0]) == 2) {
            r = tr + KN[d][0] / 2; c = tc + KN[d][1];
        } else {
            r = tr + KN[d][0]; c = tc + KN[d][1] / 2;
        }
        if (in_board(r, c) && g->b[r * 9 + c] == 0) return 1;
    }

    /* bishop: diagonal two, eye empty, source on own side of river */
    for (d = 0; d < 4; d++) {
        sr = tr + BP[d][0]; sc = tc + BP[d][1];
        if (!in_board(sr, sc) || g->b[sr * 9 + sc] != by * 3) continue;
        if (by == 1 ? sr >= 5 : sr <= 4) continue;
        r = tr + BP[d][0] / 2; c = tc + BP[d][1] / 2;
        if (g->b[r * 9 + c] == 0) return 1;
    }

    /* advisor / king: one step, inside attacker's palace */
    for (d = 0; d < 8; d++) {
        int dr = (d < 4) ? AD[d][0] : DD[d - 4][0];
        int dc = (d < 4) ? AD[d][1] : DD[d - 4][1];
        sr = tr + dr; sc = tc + dc;
        if (!in_board(sr, sc)) continue;
        if (by == 1 ? !(sr <= 2 && sc >= 3 && sc <= 5) : !(sr >= 7 && sc >= 3 && sc <= 5)) continue;
        p = g->b[sr * 9 + sc];
        if (p == by * (d < 4 ? 2 : 1)) return 1;
    }

    /* pawn: forward or (after crossing) sideways */
    sr = tr - by; sc = tc;
    if (in_board(sr, sc) && g->b[sr * 9 + sc] == by * 7) return 1;
    if (by == 1 ? tr >= 5 : tr <= 4) {
        if (tc > 0 && g->b[tr * 9 + tc - 1] == by * 7) return 1;
        if (tc < 8 && g->b[tr * 9 + tc + 1] == by * 7) return 1;
    }
    return 0;
}

static int king_in_check(XQ *g, int side) {
    u8 kr, kc;
    if (side == 1) { kr = g->kr; kc = g->kc; }
    else { kr = g->br; kc = g->bc; }
    if (kr >= 10 || kc >= 9) return 0;
    return is_attacked(g, kr, kc, -side);
}

/* ---------- move generation ---------- */

static u16 packmove(int sr, int sc, int er, int ec) {
    return (u16)(sr | (sc << 4) | (er << 8) | (ec << 12));
}

static int gen_pseudo(XQ *g, u16 *out, int caps_only) {
    int r, c, n = 0, d, sr, sc, er, ec;
    i8 p;
    for (r = 0; r < 10; r++) {
        for (c = 0; c < 9; c++) {
            p = g->b[r * 9 + c];
            if (!p || (p > 0 ? 1 : -1) != g->side) continue;
            switch (p > 0 ? p : -p) {
            case 1: /* king */
                for (d = 0; d < 4; d++) {
                    er = r + DD[d][0]; ec = c + DD[d][1];
                    if (!in_board(er, ec)) continue;
                    if (g->side == 1 ? !(er <= 2 && ec >= 3 && ec <= 5) : !(er >= 7 && ec >= 3 && ec <= 5)) continue;
                    if (g->b[er * 9 + ec] && (g->b[er * 9 + ec] > 0 ? 1 : -1) == g->side) continue;
                    if (caps_only && !g->b[er * 9 + ec]) continue;
                    out[n++] = packmove(r, c, er, ec);
                }
                break;
            case 2: /* advisor */
                for (d = 0; d < 4; d++) {
                    er = r + AD[d][0]; ec = c + AD[d][1];
                    if (!in_board(er, ec)) continue;
                    if (g->side == 1 ? !(er <= 2 && ec >= 3 && ec <= 5) : !(er >= 7 && ec >= 3 && ec <= 5)) continue;
                    if (g->b[er * 9 + ec] && (g->b[er * 9 + ec] > 0 ? 1 : -1) == g->side) continue;
                    if (caps_only && !g->b[er * 9 + ec]) continue;
                    out[n++] = packmove(r, c, er, ec);
                }
                break;
            case 3: /* bishop */
                for (d = 0; d < 4; d++) {
                    er = r + BP[d][0]; ec = c + BP[d][1];
                    if (!in_board(er, ec)) continue;
                    if (g->side == 1 ? er >= 5 : er <= 4) continue;
                    sr = r + BP[d][0] / 2; sc = c + BP[d][1] / 2;
                    if (g->b[sr * 9 + sc]) continue;
                    if (g->b[er * 9 + ec] && (g->b[er * 9 + ec] > 0 ? 1 : -1) == g->side) continue;
                    if (caps_only && !g->b[er * 9 + ec]) continue;
                    out[n++] = packmove(r, c, er, ec);
                }
                break;
            case 4: /* rook */
                for (d = 0; d < 4; d++) {
                    er = r + DD[d][0]; ec = c + DD[d][1];
                    while (in_board(er, ec)) {
                        i8 t = g->b[er * 9 + ec];
                        if (t && (t > 0 ? 1 : -1) == g->side) break;
                        if (t || !caps_only) out[n++] = packmove(r, c, er, ec);
                        if (t) break;
                        er += DD[d][0]; ec += DD[d][1];
                    }
                }
                break;
            case 5: /* knight */
                for (d = 0; d < 8; d++) {
                    er = r + KN[d][0]; ec = c + KN[d][1];
                    if (!in_board(er, ec)) continue;
                    if (iabs(KN[d][0]) == 2) sr = r + KN[d][0] / 2, sc = c;
                    else sr = r, sc = c + KN[d][1] / 2;
                    if (g->b[sr * 9 + sc]) continue;
                    if (g->b[er * 9 + ec] && (g->b[er * 9 + ec] > 0 ? 1 : -1) == g->side) continue;
                    if (caps_only && !g->b[er * 9 + ec]) continue;
                    out[n++] = packmove(r, c, er, ec);
                }
                break;
            case 6: /* cannon */
                for (d = 0; d < 4; d++) {
                    er = r + DD[d][0]; ec = c + DD[d][1];
                    int screen = 0;
                    while (in_board(er, ec)) {
                        i8 t = g->b[er * 9 + ec];
                        if (!screen) {
                            if (t) screen = 1;
                            else if (!caps_only) out[n++] = packmove(r, c, er, ec);
                        } else if (t) {
                            if ((t > 0 ? 1 : -1) != g->side) out[n++] = packmove(r, c, er, ec);
                            break;
                        }
                        er += DD[d][0]; ec += DD[d][1];
                    }
                }
                break;
            default: /* pawn */
                {
                    int dirs[3][2] = {{g->side, 0}, {0, 1}, {0, -1}};
                    int nd = (g->side == 1 ? r >= 5 : r <= 4) ? 3 : 1;
                    for (d = 0; d < nd; d++) {
                        er = r + dirs[d][0]; ec = c + dirs[d][1];
                        if (!in_board(er, ec)) continue;
                        if (g->b[er * 9 + ec] && (g->b[er * 9 + ec] > 0 ? 1 : -1) == g->side) continue;
                        if (caps_only && !g->b[er * 9 + ec]) continue;
                        out[n++] = packmove(r, c, er, ec);
                    }
                }
                break;
            }
        }
    }
    return n;
}

static int sensitive(int sr, int sc, int er, int ec, int kr, int kc) {
    return sr == kr || sc == kc || er == kr || ec == kc ||
           (iabs(sr - kr) == 1 && iabs(sc - kc) == 1);
}

static int gen_legal(XQ *g, u16 *out, int caps_only) {
    u16 tmp[MAX_MOVES];
    int n = gen_pseudo(g, tmp, caps_only);
    int us = g->side;
    int kr = us == 1 ? g->kr : g->br;
    int kc = us == 1 ? g->kc : g->bc;
    int checked = king_in_check(g, us);
    int m = 0, i;
    for (i = 0; i < n; i++) {
        u16 mv = tmp[i];
        int sr = mv & 15, sc = (mv >> 4) & 15, er = (mv >> 8) & 15, ec = (mv >> 12) & 15;
        if (!checked && kr < 10 && !sensitive(sr, sc, er, ec, kr, kc)) {
            out[m++] = mv;
            continue;
        }
        {
            i8 cap = make_move(g, mv, 0);
            if (!king_in_check(g, us)) out[m++] = mv;
            undo_move(g, mv, cap);
        }
    }
    return m;
}

/* ---------- make / undo ---------- */

static i8 make_move(XQ *g, u16 mv, int track) {
    int sr = mv & 15, sc = (mv >> 4) & 15, er = (mv >> 8) & 15, ec = (mv >> 12) & 15;
    int from = sr * 9 + sc, to = er * 9 + ec;
    i8 p = g->b[from], cap = g->b[to];
    int idx = g->hlen;
    g->zh[idx] = g->z;
    g->ch_side[idx] = (u8)(g->side > 0 ? 1 : 2);
    g->ch_gave[idx] = 255;
    g->mh[idx] = mv;
    g->caph[idx] = cap;
    g->hm[idx] = (u16)g->halfmove;
    g->hlen = idx + 1;
    g->z ^= Z[p + 7][from] ^ Z[cap + 7][to] ^ Z[p + 7][to];
    if (g->side == -1) g->z ^= ZSIDE;
    if (cap || iabs(p) == 7) g->halfmove = 0; else g->halfmove++;
    g->b[to] = p; g->b[from] = 0;
    if (p == 1) { g->kr = (u8)er; g->kc = (u8)ec; }
    else if (p == -1) { g->br = (u8)er; g->bc = (u8)ec; }
    if (cap == 1) { g->kr = 255; }
    else if (cap == -1) { g->br = 255; }
    g->side = (i8)-g->side;
    if (track) g->ch_gave[idx] = (u8)(king_in_check(g, g->side) ? 1 : 0);
    return cap;
}

static void undo_move(XQ *g, u16 mv, i8 cap) {
    int sr = mv & 15, sc = (mv >> 4) & 15, er = (mv >> 8) & 15, ec = (mv >> 12) & 15;
    int from = sr * 9 + sc, to = er * 9 + ec;
    i8 p = g->b[to];
    g->side = (i8)-g->side;
    g->b[from] = p; g->b[to] = cap;
    if (p == 1) { g->kr = (u8)sr; g->kc = (u8)sc; }
    else if (p == -1) { g->br = (u8)sr; g->bc = (u8)sc; }
    if (cap == 1) { g->kr = (u8)er; g->kc = (u8)ec; }
    else if (cap == -1) { g->br = (u8)er; g->bc = (u8)ec; }
    g->hlen--;
    g->z = g->zh[g->hlen];
    g->halfmove = g->hm[g->hlen];
}

static int prior_count(XQ *g) {
    int i, n = 0;
    for (i = 0; i < g->hlen; i++) if (g->zh[i] == g->z) n++;
    return n;
}

/* ---------- long check (Tiantian Xiangqi rule) ---------- */

static int longcheck_state(XQ *g) {
    int first = -1, i, cr = 0, cb = 0, ar = 1, ab = 1;
    int parent[90], root_count[90], nroot = 0;
    if (g->hlen < 4) return 0;
    for (i = 0; i < g->hlen; i++) if (g->zh[i] == g->z) { first = i; break; }
    if (first < 0) return 0;
    /* Count only inside the repetition window [first, hlen). Early-game moves
     * before the first occurrence of the current position must not veto the
     * perpetual-check detection (parity with r6 _longcheck_state). */
    for (i = first; i < g->hlen; i++) {
        int sd = g->ch_side[i], gave = g->ch_gave[i];
        if (sd == 1) { cr++; if (gave != 1) ar = 0; }
        else { cb++; if (gave != 1) ab = 0; }
    }
    {
        int red_long = cr >= 2 && ar, black_long = cb >= 2 && ab;
        int side, cnt, limit, n;
        if (red_long && black_long) return 2;
        if (!red_long && !black_long) return 0;
        side = red_long ? 1 : -1;
        cnt = red_long ? cr : cb;
        for (i = 0; i < 90; i++) parent[i] = i;
        for (i = first; i < g->hlen; i++) {
            if ((g->ch_side[i] == 1 ? 1 : -1) != side) continue;
            int a = g->mh[i] & 15, b = (g->mh[i] >> 8) & 15;
            while (parent[a] != a) a = parent[a];
            while (parent[b] != b) b = parent[b];
            if (a != b) parent[b] = a;
        }
        for (i = 0; i < 90; i++) root_count[i] = 0;
        for (i = first; i < g->hlen; i++) {
            if ((g->ch_side[i] == 1 ? 1 : -1) != side) continue;
            int a = g->mh[i] & 15, b = (g->mh[i] >> 8) & 15;
            while (parent[a] != a) a = parent[a];
            while (parent[b] != b) b = parent[b];
            if (!root_count[a]) { root_count[a] = 1; nroot++; }
            if (!root_count[b]) { root_count[b] = 1; nroot++; }
        }
        n = nroot < 1 ? 1 : nroot;
        limit = 6 * (n < 3 ? n : 3);
        if (cnt <= limit) return 1;
        return side == 1 ? 3 : 4;
    }
}

/* ---------- evaluation & search ---------- */

static int evaluate(XQ *g) {
    int sc = 0, i;
    for (i = 0; i < 90; i++) {
        i8 p = g->b[i];
        if (!p) continue;
        int v = PVAL[iabs(p)];
        int r = i / 9, c = i % 9, t = iabs(p);
        if (t == 7) v += (p > 0 ? (r - 3) * 8 : (6 - r) * 8) + (4 - iabs(c - 4)) * 2;
        else if (t == 4 || t == 5 || t == 6) v += (4 - iabs(c - 4)) * 3;
        sc += p > 0 ? v : -v;
    }
    return sc;
}

static int eval_rel(XQ *g) { return g->side == 1 ? evaluate(g) : -evaluate(g); }

static int time_up(XQ *g) {
    if ((g->nodes & 1023) == 0 && (u64)now_ms() >= deadline) timed_out = 1;
    return timed_out;
}

static void order_moves(XQ *g, u16 *moves, int n, int ply, u16 ttmove) {
    int i, j;
    for (i = 1; i < n; i++) {
        u16 m = moves[i];
        int s = 0, sr = m & 15, sc = (m >> 4) & 15, er = (m >> 8) & 15, ec = (m >> 12) & 15;
        i8 victim = g->b[er * 9 + ec], attacker = g->b[sr * 9 + sc];
        if (m == ttmove) s = 1000000;
        else if (victim) s = 10000 + PVAL[iabs(victim)] * 10 - PVAL[iabs(attacker)] / 100;
        else if (m == g->killer[ply][0]) s = 9000;
        else if (m == g->killer[ply][1]) s = 8000;
        else s = g->hist[attacker + 7][er * 9 + ec];
        j = i - 1;
        while (j >= 0) {
            u16 prev = moves[j];
            int ps = 0, psr = prev & 15, psc = (prev >> 4) & 15, per = (prev >> 8) & 15, pec = (prev >> 12) & 15;
            i8 pv = g->b[per * 9 + pec], pa = g->b[psr * 9 + psc];
            if (prev == ttmove) ps = 1000000;
            else if (pv) ps = 10000 + PVAL[iabs(pv)] * 10 - PVAL[iabs(pa)] / 100;
            else if (prev == g->killer[ply][0]) ps = 9000;
            else if (prev == g->killer[ply][1]) ps = 8000;
            else ps = g->hist[pa + 7][per * 9 + pec];
            if (ps >= s) break;
            moves[j + 1] = prev;
            j--;
        }
        moves[j + 1] = m;
    }
}

static int qsearch(XQ *g, int alpha, int beta, int ply, int qd) {
    int checked, stand = 0, n, i, best;
    u16 moves[MAX_MOVES];
    g->nodes++;
    if (time_up(g)) return eval_rel(g);
    if (qd >= 12) return eval_rel(g);
    checked = king_in_check(g, g->side);
    if (!checked) {
        stand = eval_rel(g);
        if (stand >= beta) return beta;
        if (stand > alpha) alpha = stand;
        if (qd >= 10) return stand;
    }
    n = gen_legal(g, moves, !checked);
    if (!n) return checked ? -MATE + ply : stand;
    order_moves(g, moves, n, ply < MAX_PLY ? ply : MAX_PLY - 1, 0);
    best = checked ? -INF : stand;
    for (i = 0; i < n; i++) {
        i8 cap = make_move(g, moves[i], 0);
        int sc = -qsearch(g, -beta, -alpha, ply + 1, qd + 1);
        undo_move(g, moves[i], cap);
        if (timed_out) break;
        if (sc > best) best = sc;
        if (sc > alpha) alpha = sc;
        if (alpha >= beta) break;
    }
    return best;
}

static int absearch(XQ *g, int depth, int alpha, int beta, int ply, int allow_null) {
    int a0 = alpha, checked, n, i, best = -INF, ttmove = 0;
    u16 moves[MAX_MOVES];
    u64 key;
    TTEntry *te;
    g->nodes++;
    if (time_up(g)) return eval_rel(g);
    if (g->halfmove >= 120 || prior_count(g) >= 2) return 0;
    checked = king_in_check(g, g->side);
    if (checked && depth < 16) depth++;
    if (depth <= 0) return qsearch(g, alpha, beta, ply, 0);
    key = g->z;
    te = &g->tt[key & (TT_SIZE - 1)];
    if (te->key == key && te->depth >= depth) {
        if (te->flag == 0) return te->val;
        if (te->flag == 1 && te->val >= beta) return te->val;
        if (te->flag == 2 && te->val <= alpha) return te->val;
        ttmove = te->move;
    }
    if (allow_null && depth >= 3 && !checked && ply > 0) {
        int sc;
        g->side = (i8)-g->side; g->z ^= ZSIDE;
        sc = -absearch(g, depth - 3, -beta, -beta + 1, ply + 1, 0);
        g->side = (i8)-g->side; g->z ^= ZSIDE;
        if (timed_out) return eval_rel(g);
        if (sc >= beta) return beta;
    }
    n = gen_legal(g, moves, 0);
    if (!n) return checked ? -MATE + ply : 0;
    order_moves(g, moves, n, ply < MAX_PLY ? ply : MAX_PLY - 1, ttmove);
    for (i = 0; i < n; i++) {
        i8 cap = make_move(g, moves[i], 0);
        int sc;
        if (i == 0) sc = -absearch(g, depth - 1, -beta, -alpha, ply + 1, 1);
        else {
            sc = -absearch(g, depth - 1, -alpha - 1, -alpha, ply + 1, 1);
            if (sc > alpha && sc < beta) sc = -absearch(g, depth - 1, -beta, -alpha, ply + 1, 1);
        }
        undo_move(g, moves[i], cap);
        if (timed_out) break;
        if (sc > best) best = sc;
        if (sc > alpha) alpha = sc;
        if (alpha >= beta) {
            if (!cap && ply < MAX_PLY) {
                if (g->killer[ply][0] != moves[i]) {
                    g->killer[ply][1] = g->killer[ply][0];
                    g->killer[ply][0] = moves[i];
                }
                {
                    i8 att = g->b[(moves[i] & 15) * 9 + ((moves[i] >> 4) & 15)];
                    int to = ((moves[i] >> 8) & 15) * 9 + ((moves[i] >> 12) & 15);
                    g->hist[att + 7][to] += depth * depth;
                }
            }
            break;
        }
    }
    if (!timed_out || best > -INF) {
        te->key = key;
        te->val = best > -INF ? best : alpha;
        te->depth = (i16)depth;
        te->flag = best <= a0 ? 2 : (best >= beta ? 1 : 0);
        te->move = moves[0];
    }
    return best > -INF ? best : alpha;
}

__attribute__((export_name("xq_ai_move")))
u16 xq_ai_move(int max_depth, int ms) {
    XQ *g = &G;
    u16 moves[MAX_MOVES], best = 0xffff, completed = 0xffff, prev = 0xffff;
    int n = gen_legal(g, moves, 0), d, i;
    int t0 = (int)now_ms();
    int score = 0;
    if (!n) return 0xffff;
    /* Tiantian ban: filter the root like r6 does (see xq_r6core.c). */
    {
        u16 filt[MAX_MOVES];
        int fn = lc_filter_moves(g, moves, n, filt);
        if (fn > 0 && fn < n) { for (i = 0; i < fn; i++) moves[i] = filt[i]; n = fn; }
    }
    deadline = (u64)(t0 + (ms > 0 ? ms : 1000));
    timed_out = 0;
    g->nodes = 0;
    for (d = 1; d <= max_depth; d++) {
        int alpha = -INF, cur = 0xffff, bestsc = -INF;
        u16 root[MAX_MOVES];
        int rn = n, j;
        for (j = 0; j < rn; j++) root[j] = moves[j];
        if (prev != 0xffff) {
            for (j = 0; j < rn; j++) if (root[j] == prev) {
                u16 t = root[0]; root[0] = prev; root[j] = t; break;
            }
        }
        order_moves(g, root, rn, 0, g->tt[g->z & (TT_SIZE - 1)].key == g->z ? g->tt[g->z & (TT_SIZE - 1)].move : 0);
        for (i = 0; i < rn; i++) {
            i8 cap;
            int sc;
            if (timed_out || time_up(g)) break;
            cap = make_move(g, root[i], 0);
            sc = -absearch(g, d - 1, -INF, -alpha, 1, 1);
            undo_move(g, root[i], cap);
            if (timed_out) break;
            if (sc > bestsc) { bestsc = sc; cur = root[i]; }
            if (sc > alpha) alpha = sc;
        }
        if (cur != 0xffff && !timed_out) {
            completed = cur; score = bestsc; g->st_depth = d;
            for (j = 0; j < n; j++) if (moves[j] == cur) {
                u16 t = moves[0]; moves[0] = cur; moves[j] = t; break;
            }
            prev = cur;
        }
        if (timed_out) break;
    }
    best = completed == 0xffff ? moves[0] : completed;
    g->st_nodes = (i32)g->nodes;
    g->st_ms = (int)now_ms() - t0;
    g->st_nps = g->st_ms > 0 ? (i32)(g->nodes * 1000 / (u64)g->st_ms) : 0;
    g->st_score = score;
    return best;
}

__attribute__((export_name("xq_stats")))
void xq_stats(i32 *out) {
    out[0] = G.st_nodes; out[1] = G.st_depth; out[2] = G.st_ms;
    out[3] = G.st_nps; out[4] = G.st_score;
}

/* ---------- exported UI-facing API ---------- */

__attribute__((export_name("xq_board")))
void xq_board(u8 *out) { board_to(&G, out); }

__attribute__((export_name("xq_side")))
int xq_side(void) { return G.side; }

/* UI-only long-check ban: drop moves that return to a position seen in the cycle. */
static int lc_filter_moves(XQ *g, u16 *in, int n, u16 *out) {
    int st = longcheck_state(g), mover = g->side == 1 ? 3 : 4;
    int m = 0, i, j, first = 0;
    if (st != mover) { for (i = 0; i < n; i++) out[i] = in[i]; return n; }
    /* Ban list = positions inside the repetition cycle only (parity with r6
     * _lc_filter), not the whole game history. */
    for (i = 0; i < g->hlen; i++) if (g->zh[i] == g->z) { first = i; break; }
    for (i = 0; i < n; i++) {
        int seen = 0;
        i8 cap = make_move(g, in[i], 0);
        for (j = first; j < g->hlen; j++) if (g->zh[j] == g->z) { seen = 1; break; }
        undo_move(g, in[i], cap);
        if (!seen) out[m++] = in[i];
    }
    return m;
}

__attribute__((export_name("xq_legal_moves")))
int xq_legal_moves(int sr, int sc, u16 *out) {
    u16 all[MAX_MOVES], filtered[MAX_MOVES];
    int n = gen_legal(&G, all, 0);
    n = lc_filter_moves(&G, all, n, filtered);
    {
        int m = 0, i;
        for (i = 0; i < n; i++)
            if ((filtered[i] & 15) == sr && ((filtered[i] >> 4) & 15) == sc) out[m++] = filtered[i];
        return m;
    }
}

__attribute__((export_name("xq_longcheck_state")))
int xq_longcheck_state(void) { return longcheck_state(&G); }

__attribute__((export_name("xq_make")))
int xq_make(int sr, int sc, int er, int ec) {
    return make_move(&G, packmove(sr, sc, er, ec), 1);
}

__attribute__((export_name("xq_undo")))
void xq_undo(int sr, int sc, int er, int ec, int cap) {
    undo_move(&G, packmove(sr, sc, er, ec), (i8)cap);
}

__attribute__((export_name("xq_takeback")))
int xq_takeback(int count) {
    int i, n = 0;
    for (i = 0; i < count && G.hlen > 0; i++) {
        u16 m = G.mh[G.hlen - 1];
        i8 cap = G.caph[G.hlen - 1];
        undo_move(&G, m, cap);
        n++;
    }
    return n;
}

__attribute__((export_name("xq_move_count")))
int xq_move_count(void) { return G.hlen; }

__attribute__((export_name("xq_history_move")))
void xq_history_move(int idx, i32 *out) {
    u16 m;
    if (idx < 0 || idx >= G.hlen) { out[0] = out[1] = out[2] = out[3] = 255; out[4] = 0; return; }
    m = G.mh[idx];
    out[0] = m & 15; out[1] = (m >> 4) & 15;
    out[2] = (m >> 8) & 15; out[3] = (m >> 12) & 15;
    out[4] = G.caph[idx];
}

__attribute__((export_name("xq_in_check")))
int xq_in_check(int side) { return king_in_check(&G, side == 1 ? 1 : -1); }

__attribute__((export_name("xq_resign")))
void xq_resign(int side) { G.resigned = side == 1 ? 1 : 2; }

/* 1 if every legal evasion returns to a position already seen in the cycle */
static int lc_no_escape(XQ *g) {
    u16 tmp[MAX_MOVES];
    int n = gen_legal(g, tmp, 0), i, j, first = 0;
    for (i = 0; i < g->hlen; i++) if (g->zh[i] == g->z) { first = i; break; }
    for (i = 0; i < n; i++) {
        int seen = 0;
        i8 cap = make_move(g, tmp[i], 0);
        for (j = first; j < g->hlen; j++) if (g->zh[j] == g->z) { seen = 1; break; }
        undo_move(g, tmp[i], cap);
        if (!seen) return 0;
    }
    return 1;
}

/* 0 ongoing, 1 red win, 2 black win, 3 draw */
__attribute__((export_name("xq_result")))
int xq_result(void) {
    u16 moves[MAX_MOVES];
    int lc = longcheck_state(&G), n;
    if (G.resigned) return G.resigned == 1 ? 2 : 1;
    if (lc == 2) return 3;
    if (lc == 1) return 0;   /* ongoing suppresses the repetition draw */
    if (lc == 3 || lc == 4) {
        int sd = lc == 3 ? 1 : -1;
        if (G.side != sd) return 0;
        return lc_no_escape(&G) ? (sd == 1 ? 2 : 1) : 0;
    }
    n = gen_legal(&G, moves, 0);
    /* checkmate OR stalemate: side to move loses (parity with r6). */
    if (!n) return G.side == 1 ? 2 : 1;
    if (prior_count(&G) >= 2) return 3;
    if (G.halfmove >= 120) return 3;
    return 0;
}

/* 0 none, 1 resign, 2 long-check, 3 mate, 4 repetition, 5 natural-limit */
__attribute__((export_name("xq_end_reason")))
int xq_end_reason(void) {
    u16 moves[MAX_MOVES];
    int lc;
    if (G.resigned) return 1;
    lc = longcheck_state(&G);
    if (lc == 1) return 0;   /* ongoing: no terminal reason, mirrors xq_result */
    if (lc == 2 || ((lc == 3 || lc == 4) && G.side == (lc == 3 ? 1 : -1) && lc_no_escape(&G))) return 2;
    if (!gen_legal(&G, moves, 0)) return king_in_check(&G, G.side) ? 3 : 6;
    if (prior_count(&G) >= 2) return 4;
    if (G.halfmove >= 120) return 5;
    return 0;
}

__attribute__((export_name("xq_perft")))
u32 xq_perft(int depth) {
    u16 moves[MAX_MOVES];
    int n, i;
    u32 total = 0;
    if (depth <= 0) return 1;
    n = gen_legal(&G, moves, 0);
    if (depth == 1) return (u32)n;
    for (i = 0; i < n; i++) {
        i8 cap = make_move(&G, moves[i], 0);
        total += xq_perft(depth - 1);
        undo_move(&G, moves[i], cap);
    }
    return total;
}
