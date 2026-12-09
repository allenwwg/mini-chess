/* Standalone Xiangqi engine for WebAssembly.
 * Rule semantics follow mini_chess.py (the reference implementation).
 * Board: 10x9 flat array, +1..+7 = red K A B R H C P, -1..-7 = black.
 * Move: uint16 packed sr | sc<<4 | er<<8 | ec<<12 (0xffff = none).
 * No libc: freestanding wasm32 build via `zig cc -target wasm32-freestanding`.
 */
#include <stdint.h>
#include "pst.h"
#include "zobrist.h"   /* P2-9: CPython seed-42 table, matches r6 bit-for-bit */
#include "books.h"     /* P2-10: hand-written opening book from opening_book.py */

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
#define TT_BITS 18
#define TT_SIZE (1u << TT_BITS)
#define MAX_PLY 64
#define MAX_MOVES 160

static const int PVAL[8] = {0, 10000, 200, 200, 500, 300, 300, 100};
static const int DD[4][2] = {{0, 1}, {1, 0}, {0, -1}, {-1, 0}};
static const int KN[8][2] = {{-2,-1},{-2,1},{-1,-2},{-1,2},{1,-2},{1,2},{2,-1},{2,1}};
static const int BP[4][2] = {{-2,-2},{-2,2},{2,-2},{2,2}};
static const int AD[4][2] = {{-1,-1},{-1,1},{1,-1},{1,1}};

/* ---------- P2-11: ray tables for bitmap attack maps (mirrors r6 _init_tables) ----------
 * Row tables are indexed by the column occupancy of that row (9 bits);
 * file tables by the row occupancy of that column (10 bits). Rook masks go
 * up to and including the first blocker; cannon masks are the quiet squares
 * before the screen plus the first occupied square behind it. */
static int RR_T[9][512], RL_T[9][512];
static int RD_T[10][1024], RU_T[10][1024];
static int CR_T[9][512], CL_T[9][512];
static int CD_T[10][1024], CU_T[10][1024];
static int BB_TABLES_READY = 0;

static void init_bb_tables(void) {
    int c, o, j, scr, m, r;
    if (BB_TABLES_READY) return;
    for (c = 0; c < 9; c++) for (o = 0; o < 512; o++) {
        m = 0;
        for (j = c + 1; j < 9; j++) { m |= 1 << j; if ((o >> j) & 1) break; }
        RR_T[c][o] = m;
        m = 0;
        for (j = c - 1; j >= 0; j--) { m |= 1 << j; if ((o >> j) & 1) break; }
        RL_T[c][o] = m;
        scr = -1;
        for (j = c + 1; j < 9; j++) if ((o >> j) & 1) { scr = j; break; }
        m = 0;
        if (scr < 0) { for (j = c + 1; j < 9; j++) m |= 1 << j; }
        else {
            for (j = c + 1; j < scr; j++) m |= 1 << j;
            for (j = scr + 1; j < 9; j++) if ((o >> j) & 1) { m |= 1 << j; break; }
        }
        CR_T[c][o] = m;
        scr = -1;
        for (j = c - 1; j >= 0; j--) if ((o >> j) & 1) { scr = j; break; }
        m = 0;
        if (scr < 0) { for (j = c - 1; j >= 0; j--) m |= 1 << j; }
        else {
            for (j = c - 1; j > scr; j--) m |= 1 << j;
            for (j = scr - 1; j >= 0; j--) if ((o >> j) & 1) { m |= 1 << j; break; }
        }
        CL_T[c][o] = m;
    }
    for (r = 0; r < 10; r++) for (o = 0; o < 1024; o++) {
        m = 0;
        for (j = r + 1; j < 10; j++) { m |= 1 << j; if ((o >> j) & 1) break; }
        RD_T[r][o] = m;
        m = 0;
        for (j = r - 1; j >= 0; j--) { m |= 1 << j; if ((o >> j) & 1) break; }
        RU_T[r][o] = m;
        scr = -1;
        for (j = r + 1; j < 10; j++) if ((o >> j) & 1) { scr = j; break; }
        m = 0;
        if (scr < 0) { for (j = r + 1; j < 10; j++) m |= 1 << j; }
        else {
            for (j = r + 1; j < scr; j++) m |= 1 << j;
            for (j = scr + 1; j < 10; j++) if ((o >> j) & 1) { m |= 1 << j; break; }
        }
        CD_T[r][o] = m;
        scr = -1;
        for (j = r - 1; j >= 0; j--) if ((o >> j) & 1) { scr = j; break; }
        m = 0;
        if (scr < 0) { for (j = r - 1; j >= 0; j--) m |= 1 << j; }
        else {
            for (j = r - 1; j > scr; j--) m |= 1 << j;
            for (j = scr - 1; j >= 0; j--) if ((o >> j) & 1) { m |= 1 << j; break; }
        }
        CU_T[r][o] = m;
    }
    BB_TABLES_READY = 1;
}

static int lowbit_idx(int x) { int n = 0; while ((x & 1) == 0) { x >>= 1; n++; } return n; }

typedef struct {
    u64 key;
    i32 val;
    i16 depth;
    u8 flag;   /* 0 exact, 1 lower, 2 upper */
    u8 value_is_int;  /* P1-6: values are all integers today; kept for r6 parity */
    i32 age;          /* signed: no u8 wrap-around in the gen>=age-2 predicate */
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
    i32 mat_pst;
    int gen;
    u16 killer[MAX_PLY][2];
    i32 hist[15][90];
    /* P2-11: incremental occupancy / colour bitboards (r6 M2b).
     * ro[r] = column bitmask of occupied squares on row r;
     * co[c] = row bitmask of occupied squares on column c;
     * bb[0/1] = red/black 90-bit piece bitboard (lo 0..63, hi 64..89). */
    int ro[10];
    int co[9];
    u64 bb[2][2];
    TTEntry tt[TT_SIZE];
    /* stats ABI: 0..4 unchanged for old callers; 5=source enum, 6=soft flag. */
    i32 st_nodes, st_depth, st_ms, st_nps, st_score;
    i32 st_source;   /* 0 none, 1 search, 2 search_timeout */
    i32 st_soft;     /* 1 when soft-time early stop happened */
} XQ;

static XQ G;
static u8 SCRATCH[4096];
static u64 deadline;
static int timed_out;
/* Time management defaults: C engine soft-time off (r6 engine default);
 * xq.js opts in via xq_ai_move_ex, matching engine_pool UI override. */
static int use_soft_time = 0;
static double soft_time_factor = 0.5;
static int soft_min_depth = 2;
/* P1-3: r6 use_full_time_budget=True by default; legacy multiplier path
 * is kept behind the setter for A/B only. */
static int use_full_time_budget = 1;
static int last_base_ms = 1000;
/* P2-8: r6 defaults - all three are OFF; kept for single-variable A/B. */
static int use_mobility_eval = 0;
static int use_king_check_penalty = 0;
static int use_delta_pruning = 0;
static int delta_margin = 200;
static int delta_min_window = 1000;

__attribute__((export_name("xq_set_eval_flags")))
void xq_set_eval_flags(int mobility, int king_check, int delta) {
    use_mobility_eval = mobility ? 1 : 0;
    use_king_check_penalty = king_check ? 1 : 0;
    use_delta_pruning = delta ? 1 : 0;
}

__attribute__((export_name("xq_set_delta_params")))
void xq_set_delta_params(int margin, int min_window) {
    if (margin >= 0) delta_margin = margin;
    if (min_window > 0) delta_min_window = min_window;
}

/* P2-9: piece code -> r6 ZB index (red 1..7 -> 9..15, black -1..-7 -> 1..7, empty -> 8). */
static int zi(i8 p) { return p > 0 ? 8 + p : (p < 0 ? -p : 8); }

static int iabs(int x) { return x < 0 ? -x : x; }
static int in_board(int r, int c) { return r >= 0 && r < 10 && c >= 0 && c < 9; }
static i8 make_move(XQ *g, u16 mv, int track);
static int lc_filter_moves(XQ *g, u16 *in, int n, u16 *out);
static void undo_move(XQ *g, u16 mv, i8 cap);
static void bb_rebuild(XQ *g);

static char pchar(i8 p) {
    if (p == 0) return '.';
    if (p > 0) return "KABRHCP"[p - 1];
    return "kabrhcp"[-p - 1];
}

static int piece_contrib(i8 p, int r, int c) {
    if (!p) return 0;
    int t = p > 0 ? p : -p;
    int v = PVAL[t] + (p > 0 ? PST[t][r][c] : PST[t][9 - r][c]);
    return p > 0 ? v : -v;
}

static void recalc_mat_pst(XQ *g) {
    int i, s = 0;
    for (i = 0; i < 90; i++) s += piece_contrib(g->b[i], i / 9, i % 9);
    g->mat_pst = s;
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
        g->z ^= ZB[zi(g->b[i])][i];   /* r6 xors the empty-square key too */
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

/* P2-10: u16[16] staging buffer for the JS side to pack the move history
 * (from game start) before calling xq_book_position / xq_book_move, which
 * need a raw wasm pointer. Not used by the engine itself. */
static u16 BOOK_HIST[16];
__attribute__((export_name("xq_book_hist")))
int xq_book_hist(void) { return (int)BOOK_HIST; }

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
    for (r = 0; r < 10; r++)
        for (c = 0; c < 9; c++) G.b[r * 9 + c] = init[r][c];
    G.side = 1;
    G.hlen = 0;
    G.halfmove = 0;
    G.resigned = 0;
    G.nodes = 0;
    G.st_nodes = G.st_depth = G.st_ms = G.st_nps = G.st_score = 0;
    G.st_source = 0; G.st_soft = 0;
    init_bb_tables();
    find_kings(&G);
    zrecalc(&G);
    recalc_mat_pst(&G);
    bb_rebuild(&G);
    G.gen = 0;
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

/* ---------- P1-3 adaptive thinking time ---------- */

__attribute__((export_name("xq_set_full_time_budget")))
void xq_set_full_time_budget(int flag) { use_full_time_budget = flag ? 1 : 0; }

__attribute__((export_name("xq_adaptive_ms")))
int xq_adaptive_ms(int base_ms) {
    XQ *g = &G;
    u16 buf[MAX_MOVES];
    int i, cnt = 0, n;
    double adj, lo, hi;
    if (base_ms <= 0) base_ms = 1000;
    for (i = 0; i < 90; i++) if (g->b[i]) cnt++;
    n = gen_legal(g, buf, 0);
    adj = (double)base_ms;
    if (!use_full_time_budget) {
        /* Legacy path (r6 2658-2691): phase + complexity + check + opening-history.
         * Note r6's `elif n<10` is unreachable after `elif n<20`; preserved. */
        double mul = 1.0;
        if (cnt > 20) mul *= 0.7;
        else if (cnt > 10) mul *= 1.3;
        if (n > 45) mul *= 1.3;
        else if (n > 35) mul *= 1.1;
        else if (n < 20) mul *= 0.8;
        else if (n < 10) mul *= 0.6;
        if (king_in_check(g, g->side)) mul *= 1.5;
        if (g->hlen < 10) mul *= 0.5;
        adj *= mul;
        lo = base_ms * 0.3; hi = base_ms * 2.0;
    } else {
        /* r6 2695-2707: no opening-history halving, no phase multiplier. */
        if (n > 45) adj *= 1.2;
        else if (n < 12) adj *= 0.8;
        if (king_in_check(g, g->side)) adj *= 1.25;
        lo = base_ms * 0.8; hi = base_ms * 1.5;
    }
    if (adj < lo) adj = lo;
    if (adj > hi) adj = hi;
    return (int)(adj + 0.5);
}

__attribute__((export_name("xq_adaptive_ms0")))
int xq_adaptive_ms0(void) { return xq_adaptive_ms(last_base_ms); }

/* ---------- P2-11: incremental bitboard helpers ---------- */

static void bb_set(u64 bits[2], int s) { bits[s >> 6] |= (u64)1 << (s & 63); }
static void bb_clear(u64 bits[2], int s) { bits[s >> 6] &= ~((u64)1 << (s & 63)); }
static int bb_has(u64 bits[2], int s) { return (int)((bits[s >> 6] >> (s & 63)) & 1); }

/* Rebuild RO/CO/BB from the board truth source (same semantics as r6 M2b). */
static void bb_rebuild(XQ *g) {
    int r, c, s;
    for (r = 0; r < 10; r++) g->ro[r] = 0;
    for (c = 0; c < 9; c++) g->co[c] = 0;
    g->bb[0][0] = g->bb[0][1] = 0;
    g->bb[1][0] = g->bb[1][1] = 0;
    for (r = 0; r < 10; r++) for (c = 0; c < 9; c++) {
        i8 p = g->b[r * 9 + c];
        if (!p) continue;
        s = r * 9 + c;
        bb_set(g->bb[p > 0 ? 0 : 1], s);
        g->ro[r] |= 1 << c;
        g->co[c] |= 1 << r;
    }
}

/* ---------- make / undo ---------- */

static i8 make_move(XQ *g, u16 mv, int track) {
    int sr = mv & 15, sc = (mv >> 4) & 15, er = (mv >> 8) & 15, ec = (mv >> 12) & 15;
    int from = sr * 9 + sc, to = er * 9 + ec;
    i8 p = g->b[from], cap = g->b[to];
    g->mat_pst -= piece_contrib(p, sr, sc);
    g->mat_pst -= piece_contrib(cap, er, ec);
    g->mat_pst += piece_contrib(p, er, ec);
    int idx = g->hlen;
    g->zh[idx] = g->z;
    g->ch_side[idx] = (u8)(g->side > 0 ? 1 : 2);
    g->ch_gave[idx] = 255;
    g->mh[idx] = mv;
    g->caph[idx] = cap;
    g->hm[idx] = (u16)g->halfmove;
    g->hlen = idx + 1;
    g->z ^= ZB[zi(p)][from] ^ ZB[8][from] ^ ZB[zi(cap)][to] ^ ZB[zi(p)][to];
    if (cap || iabs(p) == 7) g->halfmove = 0; else g->halfmove++;
    g->b[to] = p; g->b[from] = 0;
    {
        int ci = p > 0 ? 0 : 1;
        bb_clear(g->bb[ci], from);
        bb_set(g->bb[ci], to);
        if (cap) bb_clear(g->bb[1 - ci], to);
        g->ro[sr] &= ~(1 << sc); g->co[sc] &= ~(1 << sr);
        g->ro[er] |= 1 << ec; g->co[ec] |= 1 << er;
    }
    if (p == 1) { g->kr = (u8)er; g->kc = (u8)ec; }
    else if (p == -1) { g->br = (u8)er; g->bc = (u8)ec; }
    if (cap == 1) { g->kr = 255; }
    else if (cap == -1) { g->br = 255; }
    g->side = (i8)-g->side;
    g->z ^= ZSIDE;   /* r6 make_move: side bit always toggles after the move */
    if (track) g->ch_gave[idx] = (u8)(king_in_check(g, g->side) ? 1 : 0);
    return cap;
}

static void undo_move(XQ *g, u16 mv, i8 cap) {
    int sr = mv & 15, sc = (mv >> 4) & 15, er = (mv >> 8) & 15, ec = (mv >> 12) & 15;
    int from = sr * 9 + sc, to = er * 9 + ec;
    i8 p = g->b[to];
    g->mat_pst -= piece_contrib(p, er, ec);
    g->mat_pst += piece_contrib(cap, er, ec);
    g->mat_pst += piece_contrib(p, sr, sc);
    g->side = (i8)-g->side;
    g->b[from] = p; g->b[to] = cap;
    {
        int ci = p > 0 ? 0 : 1;
        bb_clear(g->bb[ci], to);
        bb_set(g->bb[ci], from);
        if (cap) bb_set(g->bb[1 - ci], to);
        g->ro[sr] |= 1 << sc; g->co[sc] |= 1 << sr;
        if (!cap) { g->ro[er] &= ~(1 << ec); g->co[ec] &= ~(1 << er); }
        else { g->ro[er] |= 1 << ec; g->co[ec] |= 1 << er; }
    }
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
     * perpetual-check detection (parity with r6 _longcheck_state, which scans
     * check_history[first_idx:]). Scanning from 0 made any pre-cycle quiet
     * move clear ar/ab, so a real perpetual check was misread as "no long
     * check" and the game ended as a repetition draw. */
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

/* 90-bit attack map: lo covers squares 0..63, hi covers 64..89. */
typedef struct { u64 lo, hi; } AtkMap;
static int atk_has(AtkMap m, int sq) {
    return sq < 64 ? (int)((m.lo >> sq) & 1) : (int)((m.hi >> (sq - 64)) & 1);
}

static void build_attack_maps(XQ *g, AtkMap *red, AtkMap *black) {
    u16 buf[MAX_MOVES];
    int old = g->side, i, n, to;
    red->lo = red->hi = black->lo = black->hi = 0;
    g->side = 1;
    n = gen_pseudo(g, buf, 0);
    g->side = old;
    for (i = 0; i < n; i++) {
        to = ((buf[i] >> 8) & 15) * 9 + ((buf[i] >> 12) & 15);
        if (to < 64) red->lo |= (u64)1 << to; else red->hi |= (u64)1 << (to - 64);
    }
    g->side = -1;
    n = gen_pseudo(g, buf, 0);
    g->side = old;
    for (i = 0; i < n; i++) {
        to = ((buf[i] >> 8) & 15) * 9 + ((buf[i] >> 12) & 15);
        if (to < 64) black->lo |= (u64)1 << to; else black->hi |= (u64)1 << (to - 64);
    }
}

/* ---------- P2-11: build attack masks from incremental RO/CO/BB ---------- */

static void atk_or(AtkMap *m, int sq) {
    if (sq < 64) m->lo |= (u64)1 << sq;
    else m->hi |= (u64)1 << (sq - 64);
}

/* Squares attacked by `up` (+1 red / -1 black), excluding own-occupied
 * squares. Bit-exact with gen_pseudo(g, ..., caps_only=0) target squares,
 * which is what the legacy build_attack_maps produced (verified by xq_bb_ab). */
static void gen_side_atk_bb(XQ *g, int up, AtkMap *out) {
    u64 *bits = g->bb[up == 1 ? 0 : 1];
    int w, d, sr, sc, er, ec, t, a, s;
    for (w = 0; w < 2; w++) {
        u64 x = bits[w];
        while (x) {
            int b = 0;
            while (((x >> b) & 1) == 0) b++;
            x &= ~((u64)1 << b);
            s = w * 64 + b;
            if (s >= 90) break;
            {
                int r = s / 9, c = s % 9;
                i8 p = g->b[s];
                a = p > 0 ? p : -p;
                switch (a) {
                case 1: case 2: { /* king / advisor: palace step */
                    const int (*st)[2] = (a == 1) ? DD : AD;
                    for (d = 0; d < 4; d++) {
                        er = r + st[d][0]; ec = c + st[d][1];
                        if (!in_board(er, ec)) continue;
                        if (up == 1 ? !(er <= 2 && ec >= 3 && ec <= 5)
                                   : !(er >= 7 && ec >= 3 && ec <= 5)) continue;
                        t = g->b[er * 9 + ec];
                        if (t && ((t > 0) ? 1 : -1) == up) continue;
                        atk_or(out, er * 9 + ec);
                    }
                    break;
                }
                case 3: /* bishop: diagonal two, eye clear, own side of river */
                    for (d = 0; d < 4; d++) {
                        er = r + BP[d][0]; ec = c + BP[d][1];
                        if (!in_board(er, ec)) continue;
                        if (up == 1 ? er >= 5 : er <= 4) continue;
                        sr = r + BP[d][0] / 2; sc = c + BP[d][1] / 2;
                        if (g->b[sr * 9 + sc]) continue;
                        t = g->b[er * 9 + ec];
                        if (t && ((t > 0) ? 1 : -1) == up) continue;
                        atk_or(out, er * 9 + ec);
                    }
                    break;
                case 4: case 6: { /* rook / cannon via precomputed ray tables */
                    int ro = g->ro[r], co = g->co[c];
                    int rook = (a == 4);
                    int masks[4], vertical[4];
                    masks[0] = rook ? RR_T[c][ro] : CR_T[c][ro]; vertical[0] = 0;
                    masks[1] = rook ? RL_T[c][ro] : CL_T[c][ro]; vertical[1] = 0;
                    masks[2] = rook ? RD_T[r][co] : CD_T[r][co]; vertical[2] = 1;
                    masks[3] = rook ? RU_T[r][co] : CU_T[r][co]; vertical[3] = 1;
                    for (d = 0; d < 4; d++) {
                        int m = masks[d];
                        while (m) {
                            int bit = m & -m; m ^= bit;
                            int idx = lowbit_idx(bit);
                            int rr = vertical[d] ? idx : r;
                            int cc = vertical[d] ? c : idx;
                            t = g->b[rr * 9 + cc];
                            if (t && ((t > 0) ? 1 : -1) == up) continue;
                            atk_or(out, rr * 9 + cc);
                        }
                    }
                    break;
                }
                case 5: /* knight: 8 steps, leg clear */
                    for (d = 0; d < 8; d++) {
                        er = r + KN[d][0]; ec = c + KN[d][1];
                        if (!in_board(er, ec)) continue;
                        if (iabs(KN[d][0]) == 2) { sr = r + KN[d][0] / 2; sc = c; }
                        else { sr = r; sc = c + KN[d][1] / 2; }
                        if (g->b[sr * 9 + sc]) continue;
                        t = g->b[er * 9 + ec];
                        if (t && ((t > 0) ? 1 : -1) == up) continue;
                        atk_or(out, er * 9 + ec);
                    }
                    break;
                default: { /* pawn: forward + sideways after crossing */
                    int dirs[3][2] = {{up, 0}, {0, 1}, {0, -1}};
                    int nd = (up == 1 ? r >= 5 : r <= 4) ? 3 : 1;
                    for (d = 0; d < nd; d++) {
                        er = r + dirs[d][0]; ec = c + dirs[d][1];
                        if (!in_board(er, ec)) continue;
                        t = g->b[er * 9 + ec];
                        if (t && ((t > 0) ? 1 : -1) == up) continue;
                        atk_or(out, er * 9 + ec);
                    }
                    break;
                }
                }
            }
        }
    }
}

static void build_attack_maps_bb(XQ *g, AtkMap *red, AtkMap *black) {
    red->lo = red->hi = black->lo = black->hi = 0;
    gen_side_atk_bb(g, 1, red);
    gen_side_atk_bb(g, -1, black);
}

static int eval_center_threats(XQ *g, AtkMap r, AtkMap b) {
    int score = 0, row, col, s, i;
    for (row = 4; row <= 5; row++) for (col = 3; col <= 5; col++) {
        s = row * 9 + col;
        if (atk_has(r, s)) score += 3;
        if (atk_has(b, s)) score -= 3;
        if (g->b[s]) score += g->b[s] > 0 ? 2 : -2;
    }
    for (i = 0; i < 90; i++) {
        i8 v = g->b[i];
        if (!v) continue;
        int a = v > 0 ? v : -v;
        if (a == 1) continue; /* threat_exclude_king */
        int is_red = v > 0;
        int attacked = is_red ? atk_has(b, i) : atk_has(r, i);
        if (!attacked) continue;
        int defended = is_red ? atk_has(r, i) : atk_has(b, i);
        int penalty = PVAL[a] / (defended ? 20 : 10);
        score += is_red ? -penalty : penalty;
    }
    return score;
}

/* r6 _eval_board_c subterms. Returns red-perspective score, same scale as r6. */
static int eval_king_safety(XQ *g, int want_red) {
    int i, kr = -1, kc = -1, defenders = 0, advance;
    i8 code = want_red ? 1 : -1;
    for (i = 0; i < 90; i++) if (g->b[i] == code) { kr = i / 9; kc = i % 9; break; }
    if (kr < 0) return 0;
    for (int dr = -1; dr <= 1; dr++) for (int dc = -1; dc <= 1; dc++) {
        if (!dr && !dc) continue;
        int nr = kr + dr, nc = kc + dc;
        if (!in_board(nr, nc)) continue;
        i8 v = g->b[nr * 9 + nc];
        if (v && (want_red ? v > 0 : v < 0)) defenders++;
    }
    advance = want_red ? kr : 9 - kr;
    /* P2-8: r6 _eval_ks_c -200 static check penalty (default OFF). */
    if (use_king_check_penalty && king_in_check(g, want_red ? 1 : -1))
        return defenders * 15 - advance * 20 - 200;
    return defenders * 15 - advance * 20;
}

static int eval_rooks(XQ *g) {
    int col, r, s;
    int rp[9], bp[9], rc[2][9], rn[2];
    int rsq[2][8], csq[2][8], hsq[2][8], hn[2], cn[2];
    for (col = 0; col < 9; col++) rp[col] = bp[col] = rc[0][col] = rc[1][col] = 0;
    for (int k = 0; k < 2; k++) { rn[k] = hn[k] = cn[k] = 0; }
    for (s = 0; s < 90; s++) {
        i8 v = g->b[s]; if (!v) continue;
        r = s / 9; col = s % 9;
        int ci = v > 0 ? 0 : 1, t = v > 0 ? v : -v;
        if (t == 4) { rc[ci][col]++; if (rn[ci] < 8) rsq[ci][rn[ci]++] = s; }
        else if (t == 7) { if (ci == 0) rp[col]++; else bp[col]++; }
        else if (t == 5) { if (hn[ci] < 8) hsq[ci][hn[ci]++] = s; }
        else if (t == 6) { if (cn[ci] < 8) csq[ci][cn[ci]++] = s; }
    }
    int score = 0;
    for (col = 0; col < 9; col++) {
        if (rc[0][col]) {
            if (!rp[col] && !bp[col]) score += 25 * rc[0][col];
            else if (!rp[col]) score += 15 * rc[0][col];
        }
        if (rc[1][col]) {
            if (!rp[col] && !bp[col]) score -= 25 * rc[1][col];
            else if (!bp[col]) score -= 15 * rc[1][col];
        }
    }
    for (int ci = 0; ci < 2; ci++) {
        if (rn[ci] != 2) continue;
        int s1 = rsq[ci][0], s2 = rsq[ci][1];
        int r1 = s1 / 9, c1 = s1 % 9, r2 = s2 / 9, c2 = s2 % 9;
        int connected = 0;
        if (r1 == r2) {
            int lo = c1 < c2 ? c1 : c2, hi = c1 < c2 ? c2 : c1;
            if (hi - lo <= 1) connected = 1;
            else {
                int clear = 1;
                for (int c = lo + 1; c < hi; c++) if (g->b[r1 * 9 + c]) { clear = 0; break; }
                connected = clear;
            }
        } else if (c1 == c2) {
            int lo = r1 < r2 ? r1 : r2, hi = r1 < r2 ? r2 : r1;
            if (hi - lo <= 1) connected = 1;
            else {
                int clear = 1;
                for (int rr = lo + 1; rr < hi; rr++) if (g->b[rr * 9 + c1]) { clear = 0; break; }
                connected = clear;
            }
        }
        if (connected) score += ci == 0 ? 30 : -30;
    }
    for (int ci = 0; ci < 2; ci++) {
        for (int h = 0; h < hn[ci]; h++) {
            int sh = hsq[ci][h], hr = sh / 9, hc = sh % 9;
            for (int c = 0; c < cn[ci]; c++) {
                int sc = csq[ci][c], sr = sc / 9, cc = sc % 9;
                if (iabs(hr - sr) + iabs(hc - cc) <= 3) score += ci == 0 ? 10 : -10;
            }
        }
    }
    for (col = 0; col < 9; col++) {
        if (rp[col] >= 2) score -= 15 * (rp[col] - 1);
        if (bp[col] >= 2) score += 15 * (bp[col] - 1);
    }
    for (col = 0; col < 9; col++) {
        if (rp[col] > 0) {
            int neigh = (col > 0 && rp[col - 1] > 0) || (col < 8 && rp[col + 1] > 0);
            if (!neigh) score -= 8 * rp[col];
        }
        if (bp[col] > 0) {
            int neigh = (col > 0 && bp[col - 1] > 0) || (col < 8 && bp[col + 1] > 0);
            if (!neigh) score += 8 * bp[col];
        }
    }
    return score;
}

static int eval_passed(XQ *g) {
    int row, col, cc, rr, score = 0;
    for (row = 0; row < 10; row++) for (col = 0; col < 9; col++) {
        i8 v = g->b[row * 9 + col];
        if (v == 7 && row >= 5) {
            int passed = 1;
            for (cc = col - 1; cc <= col + 1 && passed; cc++) {
                if (cc < 0 || cc >= 9) continue;
                for (rr = row + 1; rr < 10; rr++) if (g->b[rr * 9 + cc] == -7) { passed = 0; break; }
            }
            if (passed) score += 15 + (row - 5) * 5;
        } else if (v == -7 && row <= 4) {
            int passed = 1;
            for (cc = col - 1; cc <= col + 1 && passed; cc++) {
                if (cc < 0 || cc >= 9) continue;
                for (rr = 0; rr < row; rr++) if (g->b[rr * 9 + cc] == 7) { passed = 0; break; }
            }
            if (passed) score -= 15 + (4 - row) * 5;
        }
    }
    return score;
}

/* P2-8: legal move count for one side (r6 get_all_legal_moves(side)). */
static int legal_count_side(XQ *g, int side) {
    u16 buf[MAX_MOVES];
    int old = g->side, n;
    g->side = (i8)side;
    n = gen_legal(g, buf, 0);
    g->side = (i8)old;
    return n;
}

static int evaluate(XQ *g) {
    /* r6's _eval_board_c: material+PST incremental + all subterms. */
    AtkMap r, b;
    int s = g->mat_pst;
    if (use_mobility_eval)
        s += (legal_count_side(g, 1) - legal_count_side(g, -1)) * 5;
    s += eval_king_safety(g, 1);
    s -= eval_king_safety(g, 0);
    build_attack_maps_bb(g, &r, &b);
    s += eval_center_threats(g, r, b);
    s += eval_rooks(g);
    s += eval_passed(g);
    return s;
}

/* Read-only evaluation export for parity testing against r6 evaluate_board (red perspective). */
__attribute__((export_name("xq_eval")))
int xq_eval(void) { return evaluate(&G); }

/* P2-11 diagnostics.
 * xq_bb_selfcheck: 0 = incremental RO/CO/BB bit-equal to a full board rebuild.
 * xq_bb_ab:        0 = bitmap attack masks bit-equal to legacy gen_pseudo build.
 * xq_bb_export:    [0..9]=RO, [10..18]=CO, [19..26]=BB (4 u64 as lo/hi i32 pairs). */
__attribute__((export_name("xq_bb_selfcheck")))
int xq_bb_selfcheck(void) {
    int diff = 0, i, j;
    int ro[10], co[9]; u64 bb[2][2];
    for (i = 0; i < 10; i++) ro[i] = G.ro[i];
    for (j = 0; j < 9; j++) co[j] = G.co[j];
    for (i = 0; i < 2; i++) for (j = 0; j < 2; j++) bb[i][j] = G.bb[i][j];
    bb_rebuild(&G);
    for (i = 0; i < 10; i++) if (ro[i] != G.ro[i]) diff++;
    for (j = 0; j < 9; j++) if (co[j] != G.co[j]) diff++;
    for (i = 0; i < 2; i++) for (j = 0; j < 2; j++) if (bb[i][j] != G.bb[i][j]) diff++;
    for (i = 0; i < 10; i++) G.ro[i] = ro[i];
    for (j = 0; j < 9; j++) G.co[j] = co[j];
    for (i = 0; i < 2; i++) for (j = 0; j < 2; j++) G.bb[i][j] = bb[i][j];
    return diff;
}

__attribute__((export_name("xq_bb_ab")))
int xq_bb_ab(void) {
    AtkMap a1, b1, a2, b2;
    build_attack_maps(&G, &a1, &b1);
    build_attack_maps_bb(&G, &a2, &b2);
    return (a1.lo != a2.lo) + (a1.hi != a2.hi)
         + (b1.lo != b2.lo) + (b1.hi != b2.hi);
}

__attribute__((export_name("xq_bb_export")))
void xq_bb_export(int *out) {
    int i, j, k = 0;
    for (i = 0; i < 10; i++) out[k++] = G.ro[i];
    for (j = 0; j < 9; j++) out[k++] = G.co[j];
    for (i = 0; i < 2; i++) for (j = 0; j < 2; j++) {
        out[k++] = (int)(G.bb[i][j] & 0xffffffffu);
        out[k++] = (int)(G.bb[i][j] >> 32);
    }
}

/* P2-9: read-only zobrist key (i64 -> JS BigInt) for r6 parity checks. */
__attribute__((export_name("xq_zkey")))
u64 xq_zkey(void) { return G.z; }

/* ---------- P2-10 hand-written opening book ---------- */
#define MV_SR(m) ((m) & 15)
#define MV_SC(m) (((m) >> 4) & 15)
#define MV_ER(m) (((m) >> 8) & 15)
#define MV_EC(m) (((m) >> 12) & 15)

/* Mirrors OpeningBook.get_book_move_by_moves() (opening_book.py:403-479). */
static int book_position_index(u16 *h, int n) {
    int a2, a3, b0, b2, b3, c0, c2;
    if (n <= 0) return 0;
    a2 = MV_ER(h[0]); a3 = MV_EC(h[0]);
    if (n == 1) {
        if (a2 == 5 && a3 == 7) return 1;
        if (a2 == 5 && a3 == 1) return 2;
        if (a2 == 2 && a3 == 4) return 3;
        if (MV_SR(h[0]) == 0 && a2 == 2) return 4;
        if (a2 == 2 && a3 == 4 && MV_SR(h[0]) == 0) return 5;
        return -1;
    }
    b0 = MV_SR(h[1]); b2 = MV_ER(h[1]); b3 = MV_EC(h[1]);
    if (n == 2) {
        if (a2 == 5 && (a3 == 1 || a3 == 7)) {
            if (b0 == 9 && b2 == 7) return 6;
            if (b2 == 5 && (b3 == 1 || b3 == 7)) return 7;
        } else if (a2 == 2 && a3 == 4) return 8;
        return -1;
    }
    c0 = MV_SR(h[2]); c2 = MV_ER(h[2]);
    if (n == 3) {
        if (a2 == 5 && (a3 == 1 || a3 == 7) && b0 == 9 && b2 == 7 && c0 == 0 && c2 == 2) return 9;
        if (a2 == 5 && b2 == 5 && c0 == 0 && c2 == 2) return 10;
        return -1;
    }
    if (n == 4 && a2 == 5 && (a3 == 1 || a3 == 7)) return 11;
    return -1;
}

__attribute__((export_name("xq_book_position")))
int xq_book_position(int ply, u16 *hist) { return book_position_index(hist, ply); }

/* Weighted pick; rnd is a uint32 from OS entropy (JS crypto.getRandomValues). */
__attribute__((export_name("xq_book_move")))
u16 xq_book_move(int ply, u16 *hist, u32 rnd) {
    int idx = book_position_index(hist, ply);
    int i, total = 0, acc = 0, cnt;
    u32 r;
    if (idx < 0) return 0xffff;
    cnt = BK_COUNT[idx];
    for (i = 0; i < cnt; i++) total += BK_WEIGHT[idx][i];
    if (total <= 0) return 0xffff;
    r = rnd % (u32)total + 1;
    for (i = 0; i < cnt; i++) {
        acc += BK_WEIGHT[idx][i];
        if (r <= (u32)acc) { G.st_source = 4; return BK_MOVES[idx][i]; }
    }
    G.st_source = 4;
    return BK_MOVES[idx][0];
}

/* EGTB is intentionally unavailable in the pure front-end build. */
__attribute__((export_name("xq_egtb_available")))
int xq_egtb_available(void) { return 0; }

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
    /* P1-7: r6 max_quiescence_depth=10, unconditional return (including when
     * in check); ply guard replaces the old qd>=12 stack safety net. */
    if (qd >= 10 || ply >= MAX_PLY - 2) return eval_rel(g);
    checked = king_in_check(g, g->side);
    if (!checked) {
        stand = eval_rel(g);
        if (stand >= beta) return beta;
        if (stand > alpha) alpha = stand;
    }
    n = gen_legal(g, moves, !checked);
    if (!n) return checked ? -MATE + ply : stand;
    order_moves(g, moves, n, ply < MAX_PLY ? ply : MAX_PLY - 1, 0);
    best = checked ? -INF : stand;
    for (i = 0; i < n; i++) {
        /* P2-8: delta pruning (r6 3260-3270), negamax-equivalent form.
         * Absolute-score branch pair collapses to stand + victim + margin < alpha. */
        if (use_delta_pruning && !checked && (beta - alpha) >= delta_min_window) {
            u16 m = moves[i];
            i8 v = g->b[((m >> 8) & 15) * 9 + ((m >> 12) & 15)];
            int a = v > 0 ? v : -v;
            if (stand + PVAL[a] + delta_margin < alpha) continue;
        }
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

static int absearch(XQ *g, int depth, int alpha, int beta, int ply, int allow_null, int ext) {
    int a0 = alpha, b0 = beta, checked, n, i, best = -INF, ttmove = 0;
    u16 moves[MAX_MOVES], bestmv = 0;
    u64 key;
    TTEntry *te;
    g->nodes++;
    if (time_up(g)) return eval_rel(g);
    if (g->halfmove >= 120 || prior_count(g) >= 2) return 0;
    checked = king_in_check(g, g->side);
    if (depth <= 0) return qsearch(g, alpha, beta, ply, 0);
    key = g->z;
    te = &g->tt[key & (TT_SIZE - 1)];
    if (te->key == key) {
        /* P1-6: r6 returns the TT move even when the entry is too shallow. */
        ttmove = te->move;
        if (te->depth >= depth) {
            if (te->flag == 0) return te->val;
            if (te->flag == 1 && te->val >= beta) return te->val;
            if (te->flag == 2 && te->val <= alpha) return te->val;
        }
    }
    if (allow_null && depth >= 3 && !checked && ply > 0) {
        int sc;
        g->side = (i8)-g->side; g->z ^= ZSIDE;
        sc = -absearch(g, depth - 3, -beta, -beta + 1, ply + 1, 0, ext);
        g->side = (i8)-g->side; g->z ^= ZSIDE;
        if (timed_out) return eval_rel(g);
        if (sc >= beta) return beta;
    }
    n = gen_legal(g, moves, 0);
    if (!n) return checked ? -MATE + ply : 0;
    order_moves(g, moves, n, ply < MAX_PLY ? ply : MAX_PLY - 1, ttmove);
    for (i = 0; i < n; i++) {
        i8 cap = make_move(g, moves[i], 1);   /* P1-4: track gives_check via ch_gave */
        int sc;
        /* P1-4/P1-5: gives_check = side-to-move after make is in check;
         * extension raises child base depth from depth-1 to depth without
         * mutating this node's depth (TT depth / LMR R use original depth). */
        int gives_check = (g->ch_gave[g->hlen - 1] == 1);
        int extended = (gives_check && ext < 16);
        int base_depth = depth - (extended ? 0 : 1);
        int new_ext = ext + (extended ? 1 : 0);
        if (i == 0) sc = -absearch(g, base_depth, -beta, -alpha, ply + 1, 1, new_ext);
        else if (i >= 4 && depth >= 3 && !cap && !extended && !gives_check) {
            int R = depth < 6 ? 1 : 2;
            sc = -absearch(g, base_depth - R, -alpha - 1, -alpha, ply + 1, 1, new_ext);
            if (sc > alpha) sc = -absearch(g, base_depth, -alpha - 1, -alpha, ply + 1, 1, new_ext);
            if (sc > alpha && sc < beta) sc = -absearch(g, base_depth, -beta, -alpha, ply + 1, 1, new_ext);
        } else {
            sc = -absearch(g, base_depth, -alpha - 1, -alpha, ply + 1, 1, new_ext);
            if (sc > alpha && sc < beta) sc = -absearch(g, base_depth, -beta, -alpha, ply + 1, 1, new_ext);
        }
        undo_move(g, moves[i], cap);
        if (timed_out) break;
        if (sc > best) { best = sc; bestmv = moves[i]; }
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
        /* P1-6: keep only when old entry is deeper AND within the last two
         * generations (r6: age >= gen-2); signed age avoids u8 wrap. */
        int keep = te->key == key && te->depth > depth &&
                   g->gen >= te->age && (g->gen - te->age) <= 2;
        if (!keep) {
            te->key = key;
            te->val = best > -INF ? best : alpha;
            te->depth = (i16)depth;
            te->flag = best <= a0 ? 2 : (best >= b0 ? 1 : 0);   /* original window */
            te->age = g->gen;
            te->value_is_int = 1;
            te->move = bestmv ? bestmv : moves[0];
        }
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
    int prev_rel = 0;   /* last completed root score, relative to root side */
    int budget = (ms > 0 ? ms : 1000);
    int soft_budget;
    last_base_ms = budget;
    budget = xq_adaptive_ms(budget);   /* P1-3: hard budget = r6 adaptive time */
    soft_budget = (int)(budget * soft_time_factor);
    if (!n) return 0xffff;
    /* Tiantian ban: when this side is over the perpetual-check limit, the root
     * must not contain moves returning into the repetition cycle (parity with
     * r6 _lc_filter_packed at the AI root). Falls back to raw moves if the
     * filter empties the list (game should already be terminal there). */
    {
        u16 filt[MAX_MOVES];
        int fn = lc_filter_moves(g, moves, n, filt);
        if (fn > 0 && fn < n) { for (i = 0; i < fn; i++) moves[i] = filt[i]; n = fn; }
    }
    deadline = (u64)(t0 + budget);
    timed_out = 0;
    g->nodes = 0;
    g->gen++;   /* P1-6: one generation per search call, matching r6 */
    g->st_source = 1;   /* search */
    g->st_soft = 0;
    for (d = 1; d <= max_depth; d++) {
        u16 root[MAX_MOVES];
        int rn = n, j, attempt, max_attempts;
        int a0 = -INF, b0 = INF;
        int stable = 0;
        if (d > 1) {
            int p, q;
            for (p = 0; p < 15; p++) for (q = 0; q < 90; q++) g->hist[p][q] /= 8;
        }
        for (j = 0; j < rn; j++) root[j] = moves[j];
        if (prev != 0xffff) {
            for (j = 0; j < rn; j++) if (root[j] == prev) {
                u16 t = root[0]; root[0] = prev; root[j] = t; break;
            }
        }
        order_moves(g, root, rn, 0, g->tt[g->z & (TT_SIZE - 1)].key == g->z ? g->tt[g->z & (TT_SIZE - 1)].move : 0);
        /* P1-1: aspiration windows. Root scores are negamax-relative, so the
         * window is built around prev_rel directly; no absolute-score
         * conversion is needed here (G1). */
        max_attempts = (d == 1) ? 1 : 4;
        for (attempt = 0; attempt < max_attempts; attempt++) {
            u16 cur = 0xffff;
            int bestsc = -INF, fail;
            if (d > 1 && attempt == 0) {
                a0 = prev_rel - 50; b0 = prev_rel + 50;
            }
            for (i = 0; i < rn; i++) {
                i8 cap;
                int sc;
                if (timed_out || time_up(g)) break;
                cap = make_move(g, root[i], 0);
                sc = -absearch(g, d - 1, -b0, -a0, 1, 1, 0);
                undo_move(g, root[i], cap);
                if (timed_out) break;
                if (sc > bestsc) { bestsc = sc; cur = root[i]; }
            }
            if (timed_out || cur == 0xffff) break;
            fail = (d > 1 && (bestsc <= a0 || bestsc >= b0));
            if (fail && attempt < max_attempts - 1) {
                if (attempt == max_attempts - 2) {
                    a0 = -INF; b0 = INF;   /* progressive: 50 -> 200 -> 800 -> full */
                } else {
                    int w = (bestsc >= b0 ? b0 - prev_rel : prev_rel - a0) * 4;
                    a0 = prev_rel - w; b0 = prev_rel + w;
                }
                continue;
            }
            stable = (prev != 0xffff && cur == prev);
            completed = cur; score = bestsc; prev_rel = bestsc; g->st_depth = d;
            for (j = 0; j < n; j++) if (moves[j] == cur) {
                u16 t = moves[0]; moves[0] = cur; moves[j] = t; break;
            }
            prev = cur;
            break;
        }
        if (timed_out) { g->st_source = 2; break; }   /* search_timeout */
        /* P1-2: soft stop only after a fully completed depth; hard deadline
         * (adaptive budget) remains the upper bound. */
        if (use_soft_time && stable && d >= soft_min_depth &&
                (int)now_ms() - t0 > soft_budget) {
            g->st_soft = 1;
            break;
        }
    }
    best = completed == 0xffff ? moves[0] : completed;
    g->st_nodes = (i32)g->nodes;
    g->st_ms = (int)now_ms() - t0;
    g->st_nps = g->st_ms > 0 ? (i32)(g->nodes * 1000 / (u64)g->st_ms) : 0;
    /* G1: expose absolute score (red positive) to match r6 last_search_stats. */
    g->st_score = (g->side == 1) ? score : -score;
    return best;
}

/* Optional soft-time override (factor given in percent, e.g. 50 = 0.5). */
__attribute__((export_name("xq_ai_move_ex")))
u16 xq_ai_move_ex(int max_depth, int ms, int soft_flag, int factor_pct, int min_depth) {
    int os = use_soft_time;
    double of = soft_time_factor;
    int om = soft_min_depth;
    u16 r;
    use_soft_time = soft_flag ? 1 : 0;
    if (factor_pct > 0) soft_time_factor = factor_pct / 100.0;
    if (min_depth > 0) soft_min_depth = min_depth;
    r = xq_ai_move(max_depth, ms);
    use_soft_time = os; soft_time_factor = of; soft_min_depth = om;
    return r;
}

__attribute__((export_name("xq_stats")))
void xq_stats(i32 *out) {
    out[0] = G.st_nodes; out[1] = G.st_depth; out[2] = G.st_ms;
    out[3] = G.st_nps; out[4] = G.st_score;
    out[5] = G.st_source; out[6] = G.st_soft;   /* 7-int ABI; 0..4 unchanged */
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
     * _lc_filter: position_history[first_idx:]), not the whole game history:
     * a move returning to a position seen long before the cycle is legal. */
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

/* longcheck_state: 0 none, 1 ongoing, 2 mutual, 3 red over, 4 black over */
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
    /* checkmate OR stalemate: side to move loses (parity with r6 winner:
     * is_checkmate == zero legal moves, regardless of check). */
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
    if (lc == 2) return 2;
    if (lc == 3 || lc == 4) {
        int sd = lc == 3 ? 1 : -1;
        if (G.side != sd) return 0;
        return lc_no_escape(&G) ? 2 : 0;   /* legal variation exists -> not terminal */
    }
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
