"""Smoke test for the 3-engine HTML UI backend: import, migrate, perft equality.

ASCII-only output, line by line. Uses the same three engine classes as the UI.
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import engine_pool as EP

OUT = os.path.join(ROOT, 'tools', '_s2_ui_smoke.out')


def log(s):
    with open(OUT, 'a', encoding='ascii', errors='replace') as f:
        f.write(s + '\n')
    print(s)


if os.path.exists(OUT):
    os.remove(OUT)
log('=== S2 UI BACKEND SMOKE ===')
log('available=' + str([(e['id'], e['available']) for e in EP.available()]))

games = {}
for eid in EP.ENGINE_IDS:
    try:
        g = EP.new_game(eid, 3, 5.0)
        games[eid] = g
        log('%s init OK board0=%s player=%s' % (eid, g.board[0][0], g.current_player))
    except Exception as exc:
        log('%s init FAIL %r' % (eid, exc))

# Migrate a real position: play 4 plies on PY, then copy to CY and EVALINC,
# and compare legal-move counts / board / side to move / zobrist key.
src = games.get('py')
if src is not None:
    for _ in range(4):
        moves = src.get_all_legal_moves()
        if not moves:
            break
        src.make_move(*moves[len(moves) // 3], track_check=False)
    log('src after 4 plies: player=%s moves=%d key=%s'
        % (src.current_player, len(src.get_all_legal_moves()), src.get_zobrist_key()))
    for eid in ('cy', 'evalinc'):
        if eid not in games:
            continue
        dst = EP.migrate(src, EP.new_game(eid, 3, 5.0))
        ok = (dst.board == src.board
              and dst.current_player == src.current_player
              and dst.get_zobrist_key() == src.get_zobrist_key()
              and len(dst.get_all_legal_moves()) == len(src.get_all_legal_moves()))
        log('migrate py->%s board_eq=%s player_eq=%s key_eq=%s moves=%d/%d OK=%s'
            % (eid, dst.board == src.board, dst.current_player == src.current_player,
               dst.get_zobrist_key() == src.get_zobrist_key(),
               len(dst.get_all_legal_moves()), len(src.get_all_legal_moves()), ok))

# Reverse migration: from evalinc back to py (UI switches both directions).
if 'evalinc' in games and 'py' in games:
    dst = EP.migrate(games['evalinc'], EP.new_game('py', 3, 5.0))
    log('migrate evalinc->py moves=%d key_eq=%s'
        % (len(dst.get_all_legal_moves()),
           dst.get_zobrist_key() == games['evalinc'].get_zobrist_key()))

log('DONE')
