"""Engine self-play -> ICCS move list + game metadata for the video pipeline."""
from __future__ import annotations

import sys
import time
from pathlib import Path

import config

sys.path.insert(0, str(config.CHESS_ROOT))
from mini_chess import ChineseChess  # noqa: E402


def play_game(max_moves: int = 40, time_per_move: float = 0.3, depth: int = 3) -> dict:
    game = ChineseChess()
    game.search_depth = depth
    game.thinking_time = time_per_move
    game.use_pro_book = False   # 关掉开局库打印，保证走法来自引擎搜索且输出干净
    game.use_opening_book = False
    game.use_endgame_book = False

    moves, t0 = [], time.time()
    for _ in range(max_moves):
        if game.game_over:
            break
        move = game.iterative_deepening_search()
        if not move:
            break
        sr, sc, er, ec = move[:4]
        moves.append(f"{chr(ord('a') + sc)}{sr}{chr(ord('a') + ec)}{er}")
        game.make_move(*move)

    winner = game.winner
    result = winner if winner else ("draw" if game.is_draw_by_repetition() else "unfinished")
    return {
        "moves": moves,
        "result": result,
        "ply": len(moves),
        "seconds": round(time.time() - t0, 2),
        "depth": depth,
        "time_per_move": time_per_move,
    }


def save_game(meta: dict, out_path: str | Path) -> Path:
    p = Path(out_path).resolve()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(__import__("json").dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    return p
