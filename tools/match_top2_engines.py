"""Two fastest engines, 1 second per move, 10 games (parallel).

Engines: bmatk (fastest) vs m2bc (second fastest). Each game runs in its own
process; colors alternate. Strict 1.0s budget via instance override of
get_adaptive_thinking_time. Books disabled. Per-move stats are recorded so
Windows thermal throttling can be detected instead of silently biasing results.

Run:
  python tools/match_top2_engines.py --games 10 --workers 10 --movetime 1.0

Outputs: tools/match_top2_game_<id>.log, data/match_top2_results.json
"""
import os
import sys
import json
import time
import math
import argparse
import contextlib
import multiprocessing as mp

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'tools'))
sys.path.insert(0, os.path.join(ROOT, 'exp_bb', 's2'))

MODULES = {}
VALS = {'K': 0, 'A': 2, 'B': 2, 'H': 4, 'C': 4.5, 'R': 9, 'P': 1}
PIECE_IDS = {'bmatk': 'mini_chess_cy_s2_bmatk', 'm2bc': 'mini_chess_cy_s2_m2bc'}


def get_mod(engine_id):
    if engine_id not in MODULES:
        import importlib
        MODULES[engine_id] = importlib.import_module(PIECE_IDS[engine_id])
    return MODULES[engine_id]


def new_engine(engine_id, movetime):
    mod = get_mod(engine_id)
    g = mod.ChineseChess()
    g.search_depth = 12
    g.thinking_time = movetime
    g.use_opening_book = False
    g.use_pro_book = False
    g.use_endgame_book = False
    g.get_adaptive_thinking_time = lambda: movetime
    g.stop_requested = False
    return g


def adjudicate(g):
    red = black = 0.0
    for row in g.board:
        for p in row:
            if p == '.':
                continue
            v = VALS.get(p.upper(), 0)
            if p.isupper():
                red += v
            else:
                black += v
    if red > black + 1:
        return 'red'
    if black > red + 1:
        return 'black'
    return 'draw'


def result_reason(g):
    loser = g.get_long_check_loser()
    if loser is not None:
        return ('black' if loser == 'red' else 'red'), 'long_check'
    if g.is_draw_by_repetition(3):
        return 'draw', 'repetition'
    if g.is_draw_by_60_moves():
        return 'draw', '60_moves'
    if g.is_checkmate('red'):
        return 'black', 'checkmate'
    if g.is_checkmate('black'):
        return 'red', 'checkmate'
    return g.winner, 'game_over'


def worker(args):
    game_id, movetime, max_plies, red_id, black_id = args
    log_path = os.path.join(ROOT, 'tools', 'match_top2_game_%02d.log' % game_id)
    rec = {
        'game': game_id, 'red': red_id, 'black': black_id,
        'winner_id': None, 'winner_color': None, 'reason': None,
        'plies': 0, 'moves': [], 'stats': [], 'error': None,
    }
    with open(log_path, 'w', encoding='utf-8') as log, \
            contextlib.redirect_stdout(log), contextlib.redirect_stderr(log):
        try:
            eng = {
                'red': new_engine(red_id, movetime),
                'black': new_engine(black_id, movetime),
            }
            while True:
                active = eng['red'] if eng['red'].current_player == 'red' else eng['black']
                other = eng['black'] if active is eng['red'] else eng['red']
                if active.winner is not None or active.is_game_over():
                    color, reason = result_reason(active)
                    rec['winner_color'] = color
                    rec['reason'] = reason
                    rec['winner_id'] = (red_id if color == 'red' else
                                        black_id if color == 'black' else None)
                    break
                if len(rec['moves']) >= max_plies:
                    color = adjudicate(active)
                    rec['winner_color'] = color
                    rec['reason'] = 'ply_limit'
                    rec['winner_id'] = (red_id if color == 'red' else
                                        black_id if color == 'black' else None)
                    break
                side = active.current_player
                side_id = red_id if side == 'red' else black_id
                t0 = time.time()
                mv = active.iterative_deepening_search()
                wall = time.time() - t0
                legal = active.get_all_legal_moves()
                if not mv or tuple(mv) not in legal:
                    rec['winner_color'] = 'black' if side == 'red' else 'red'
                    rec['winner_id'] = black_id if side == 'red' else red_id
                    rec['reason'] = 'illegal_or_none'
                    break
                mv = tuple(int(x) for x in mv)
                active.make_move(*mv)
                other.make_move(*mv)
                if active.board != other.board:
                    rec['error'] = 'board divergence'
                    break
                st = dict(active.last_search_stats or {})
                nodes = int(getattr(active, 'nodes_searched', 0) or 0)
                st.update({'side': side, 'engine': side_id, 'wall': round(wall, 3),
                           'ply': len(rec['moves']) + 1, 'nodes': nodes,
                           'nps': int(nodes / wall) if wall > 0 else 0,
                           'source': st.get('source') if nodes == 0 else 'search'})
                rec['stats'].append(st)
                rec['moves'].append(mv)
            rec['plies'] = len(rec['moves'])
        except BaseException as exc:
            import traceback
            rec['error'] = traceback.format_exc()
    return rec


def summarize(records, movetime):
    out = {'schema': 'chess/match-top2/0', 'movetime_s': movetime,
           'engines': list(PIECE_IDS), 'games': records}
    tally = {'bmatk': 0, 'm2bc': 0, 'draw': 0}
    for r in records:
        if r['winner_id'] in tally:
            tally[r['winner_id']] += 1
        elif r['winner_color'] == 'draw':
            tally['draw'] += 1
    out['tally'] = tally
    # Throttling heuristic: per engine, per-move nps < 0.8 * median(nps) after 8 plies.
    flags = []
    for eid in PIECE_IDS:
        ns = sorted(v for v in
                    (st.get('nps', 0) for r in records for st in r['stats']
                     if st.get('engine') == eid)
                    if isinstance(v, (int, float)) and v > 0)
        if len(ns) < 8:
            continue
        med = ns[len(ns) // 2]
        slow = sum(1 for n in ns if n < med * 0.8)
        flags.append({'engine': eid, 'median_nps': med, 'slow_moves': slow,
                      'total_moves': len(ns), 'throttled': slow > len(ns) * 0.1})
    out['throttle'] = flags
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--games', type=int, default=10)
    ap.add_argument('--workers', type=int, default=10)
    ap.add_argument('--movetime', type=float, default=1.0)
    ap.add_argument('--max-plies', type=int, default=200)
    ap.add_argument('--only-game', type=int, default=0,
                    help='replay one game id and patch the existing results JSON')
    args = ap.parse_args()

    tasks = []
    if args.only_game:
        game_id = args.only_game
        if (game_id - 1) % 2 == 0:
            tasks.append((game_id, args.movetime, args.max_plies, 'bmatk', 'm2bc'))
        else:
            tasks.append((game_id, args.movetime, args.max_plies, 'm2bc', 'bmatk'))
    else:
        for i in range(args.games):
            if i % 2 == 0:
                tasks.append((i + 1, args.movetime, args.max_plies, 'bmatk', 'm2bc'))
            else:
                tasks.append((i + 1, args.movetime, args.max_plies, 'm2bc', 'bmatk'))

    ctx = mp.get_context('spawn')
    print('games=%d workers=%d movetime=%.1fs max_plies=%d only_game=%d' %
          (len(tasks), args.workers, args.movetime, args.max_plies, args.only_game))
    t0 = time.time()
    with ctx.Pool(processes=min(args.workers, len(tasks))) as pool:
        records = pool.map(worker, tasks)
    if args.only_game:
        jpath = os.path.join(ROOT, 'data', 'match_top2_results.json')
        with open(jpath, encoding='utf-8') as fj:
            prior = json.load(fj)
        merged = {r['game']: r for r in prior['games']}
        merged[records[0]['game']] = records[0]
        recs = [merged[k] for k in sorted(merged)]
    else:
        recs = sorted(records, key=lambda r: r['game'])
    summary = summarize(recs, args.movetime)
    jpath = os.path.join(ROOT, 'data', 'match_top2_results.json')
    with open(jpath, 'w', encoding='utf-8') as fj:
        json.dump(summary, fj, indent=1, ensure_ascii=False)
    print('tally=%s elapsed=%.1fs' % (summary['tally'], time.time() - t0))
    for r in recs:
        print('game%02d red=%-5s black=%-5s winner=%-5s (%s) plies=%d err=%s' %
              (r['game'], r['red'], r['black'], r['winner_color'], r['reason'],
               r['plies'], 'yes' if r['error'] else 'no'))
    for f in summary['throttle']:
        print('throttle %s median_nps=%d slow=%d/%d flagged=%s' %
              (f['engine'], f['median_nps'], f['slow_moves'],
               f['total_moves'], f['throttled']))
    print('json=%s' % jpath)


if __name__ == '__main__':
    main()
