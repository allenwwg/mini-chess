"""Render clean, static text-card frames for generic text-to-video mode."""
from __future__ import annotations

import re
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

import config

BG_TOP = (18, 24, 38)
BG_BOTTOM = (32, 42, 62)
FG = (245, 246, 250)
ACCENT = (255, 193, 84)


def extract_title(text: str) -> tuple[str, str]:
    """Pull a first-line title (short, no sentence-ending punctuation) out of text."""
    lines = [ln.strip() for ln in text.strip().splitlines()]
    if not lines:
        return "", text
    first = lines[0]
    if (0 < len(first) <= 30 and not re.search(r"[。！？!?；;，,]$", first)):
        return first, "\n".join(lines[1:]).strip()
    return "", text


def split_text(text: str, max_chars: int = 70) -> list[str]:
    """Split into segments by blank lines, then Chinese/English sentence marks."""
    text = text.strip()
    if not text:
        raise ValueError("Empty text")
    blocks = [b.strip() for b in re.split(r"\n\s*\n+", text) if b.strip()]
    segments: list[str] = []
    for block in blocks:
        sentences = re.split(r"(?<=[。！？!?；;])\s*|\n+", block)
        buf = ""
        for s in sentences:
            s = s.strip()
            if not s:
                continue
            if buf and len(buf) + len(s) > max_chars:
                segments.append(buf)
                buf = s
            else:
                buf += s
        if buf:
            segments.append(buf)
    return segments or [text]


def render_card(text: str, index: int, total: int, title: str = "", out_path: str | Path | None = None) -> Image.Image:
    w, h = config.WIDTH, config.HEIGHT
    img = Image.new("RGB", (w, h), BG_TOP)
    draw = ImageDraw.Draw(img)
    for y in range(h):
        t = y / max(1, h - 1)
        draw.line([(0, y), (w, y)], fill=tuple(int(BG_TOP[i] + (BG_BOTTOM[i] - BG_TOP[i]) * t) for i in range(3)))

    font_path = config.find_font()
    scale = 1.25 if config.PORTRAIT else 1.0
    f_title = ImageFont.truetype(font_path, int(38 * scale)) if font_path else ImageFont.load_default()
    f_body = ImageFont.truetype(font_path, int(44 * scale)) if font_path else ImageFont.load_default()
    f_small = ImageFont.truetype(font_path, int(22 * scale)) if font_path else ImageFont.load_default()

    # 安全边距：左右各留 90px，避开手机边框/圆角遮挡
    margin = 90 if config.PORTRAIT else 70
    max_width = w - 2 * margin

    # 先排版正文，算出整体高度，再把「标题+正文」作为一块垂直居中
    lines, cur = [], ""
    for ch in text:
        test = cur + ch
        bbox = draw.textbbox((0, 0), test, font=f_body)
        if bbox[2] - bbox[0] > max_width and cur:
            lines.append(cur)
            cur = ch
        else:
            cur = test
    if cur:
        lines.append(cur)
    lines = lines[:6]

    line_h = int(64 * scale)
    body_h = len(lines) * line_h

    title_lines = []
    title_h = 0
    if title:
        t = title[:40]
        tb = draw.textbbox((0, 0), t, font=f_title)
        title_h = (tb[3] - tb[1]) + 18 + int(3 * scale)  # 字高 + 间距 + 下划线
        title_lines.append((t, tb[2] - tb[0]))

    gap = 36 if title else 0
    block_h = title_h + gap + body_h
    y = max(120, (h - block_h) // 2 - (60 if config.PORTRAIT else 0))

    if title:
        t, tw = title_lines[0]
        draw.text((margin, y), t, font=f_title, fill=ACCENT)
        underline_y = y + (draw.textbbox((0, 0), t, font=f_title)[3] - draw.textbbox((0, 0), t, font=f_title)[1]) + 10
        draw.line([(margin, underline_y), (margin + min(tw, max_width), underline_y)],
                  fill=ACCENT, width=max(2, int(3 * scale)))
        y += title_h + gap

    for line in lines:
        draw.text((margin, y), line, font=f_body, fill=FG)
        y += line_h

    page_y = h - (150 if config.PORTRAIT else 60)
    draw.text((margin, page_y), f"{index + 1:02d} / {total:02d}", font=f_small, fill=ACCENT)
    if out_path:
        img.save(out_path)
    return img
