"""Render Chinese-chess board frames from ICCS move lists using Pillow.

Reuses the engine board representation in mini_chess.py (10x9, red uppercase,
black lowercase). No browser / Playwright needed: frames are drawn directly.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

import config

sys.path.insert(0, str(config.CHESS_ROOT))
from mini_chess import ChineseChess  # noqa: E402

ICCS_RE = re.compile(r"^[a-i][0-9][a-i][0-9]$")
PIECE_CN = {
    "K": "帅", "A": "仕", "B": "相", "R": "车", "H": "马", "C": "炮", "P": "兵",
    "k": "将", "a": "士", "b": "象", "r": "车", "h": "马", "c": "炮", "p": "卒",
}


def iccs_to_move(s: str):
    s = (s or "").strip().lower()
    if not ICCS_RE.match(s):
        raise ValueError(f"Invalid ICCS move: {s!r}")
    return (int(s[1]), ord(s[0]) - ord("a"), int(s[3]), ord(s[2]) - ord("a"))


def build_states(moves: list[str], strict: bool = True) -> tuple[list[dict], list[str]]:
    """Return (states, skipped); states = [initial, after move 1, ...].

    strict=True raises on illegal moves (hand-written scripts); strict=False skips
    illegal moves so LLM-generated move lists never break the pipeline.
    """
    engine = ChineseChess()
    states = [{"board": [row[:] for row in engine.board], "last_move": None}]
    skipped: list[int] = []
    for idx, mv in enumerate(moves):
        try:
            sr, sc, er, ec = iccs_to_move(mv)
        except ValueError:
            if strict:
                raise
            skipped.append(idx)
            continue
        if engine.board[er][ec] != "." and engine.is_red_piece(engine.board[er][ec]) == engine.is_red_piece(engine.board[sr][sc]):
            if strict:
                raise ValueError(f"Move {mv} captures own piece at ply {len(states)}")
            skipped.append(idx)
            continue
        if (sr, sc, er, ec) not in engine.get_all_legal_moves():
            if strict:
                raise ValueError(f"Illegal move {mv} at ply {len(states)}")
            skipped.append(idx)
            continue
        engine.make_move(sr, sc, er, ec)
        states.append({"board": [row[:] for row in engine.board], "last_move": (sr, sc, er, ec)})
    return states, skipped


def render_board(board, last_move=None, caption: str = "", out_path: str | Path | None = None) -> Image.Image:
    img = Image.new("RGB", (config.WIDTH, config.HEIGHT), "#f3e4c4")
    draw = ImageDraw.Draw(img)
    font_path = config.find_font()
    f_piece = ImageFont.truetype(font_path, 34) if font_path else ImageFont.load_default()
    f_label = ImageFont.truetype(font_path, 26) if font_path else ImageFont.load_default()
    f_small = ImageFont.truetype(font_path, 18) if font_path else ImageFont.load_default()

    cell = 58
    pad = 36
    gw = 8 * cell + 2 * pad
    gh = 9 * cell + 2 * pad
    ox = (config.WIDTH - gw) // 2
    oy = (config.HEIGHT - gh) // 2

    def px(col):
        return ox + pad + col * cell

    def py(row):
        return oy + pad + (9 - row) * cell  # engine row 9 (black) drawn at top

    # highlight previous move squares
    if last_move:
        for r, c in ((last_move[0], last_move[1]), (last_move[2], last_move[3])):
            x, y = px(c), py(r)
            draw.ellipse([x - 26, y - 26, x + 26, y + 26], fill="#ffe9a8", outline="#d99b2b", width=2)

    line = "#8b4513"
    for i in range(10):
        draw.line([(px(0), py(i)), (px(8), py(i))], fill=line, width=2)
    for j in range(9):
        draw.line([(px(j), py(0)), (px(j), py(4))], fill=line, width=2)
        draw.line([(px(j), py(5)), (px(j), py(9))], fill=line, width=2)
    # palaces
    for c0, rows in ((3, (7, 9)), (3, (0, 2))):
        draw.line([(px(c0), py(rows[0])), (px(c0 + 2), py(rows[1]))], fill=line, width=2)
        draw.line([(px(c0 + 2), py(rows[0])), (px(c0), py(rows[1]))], fill=line, width=2)
    draw.text((px(1), (py(4) + py(5)) // 2 - 16), "楚 河", font=f_label, fill=line)
    draw.text((px(5), (py(4) + py(5)) // 2 - 16), "汉 界", font=f_label, fill=line)

    for r in range(10):
        for c in range(9):
            p = board[r][c]
            if p == ".":
                continue
            x, y = px(c), py(r)
            red = p.isupper()
            draw.ellipse([x - 25, y - 25, x + 25, y + 25], fill="#fffaf0",
                         outline="#c0392b" if red else "#202020", width=3)
            text = PIECE_CN.get(p, p)
            bbox = draw.textbbox((0, 0), text, font=f_piece)
            draw.text((x - (bbox[2] - bbox[0]) / 2, y - (bbox[3] - bbox[1]) / 2 - 4),
                      text, font=f_piece, fill="#c0392b" if red else "#202020")

    draw.text((24, 18), "迷你象棋 · 引擎解说", font=f_label, fill="#6b4423")
    if caption:
        draw.text((24, config.HEIGHT - 34), caption, font=f_small, fill="#6b4423")

    if out_path:
        img.save(out_path)
    return img
