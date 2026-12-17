"""Path and runtime configuration for the chess commentary video pipeline."""
from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent
CHESS_ROOT = ROOT.parent

WIDTH = int(os.getenv("VIDEO_WIDTH", "1280"))
HEIGHT = int(os.getenv("VIDEO_HEIGHT", "720"))
FPS = int(os.getenv("VIDEO_FPS", "24"))
PORTRAIT = HEIGHT > WIDTH  # 抖音 9:16 竖屏模式

VOICE = os.getenv("VIDEO_VOICE", "zh-CN-YunxiNeural")
RATE = os.getenv("VIDEO_RATE", "+0%")

QWEN_BASE_URL = os.getenv("QWEN_BASE_URL", "http://172.28.8.209:11436/v1").rstrip("/")
QWEN_MODEL = os.getenv("QWEN_MODEL", "qwen38-local")
QWEN_API_KEY = os.getenv("QWEN_API_KEY", "qwen38-local")
QWEN_TIMEOUT = int(os.getenv("QWEN_TIMEOUT", "600"))

FONT_CANDIDATES = (
    "C:/Windows/Fonts/simhei.ttf",
    "C:/Windows/Fonts/msyh.ttc",
    "C:/Windows/Fonts/simsun.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
    "/System/Library/Fonts/PingFang.ttc",
)


def find_font() -> str | None:
    for path in FONT_CANDIDATES:
        if Path(path).exists():
            return path
    return None


def ffmpeg_exe() -> str:
    """ffmpeg binary bundled with imageio-ffmpeg (no system-wide install needed)."""
    import imageio_ffmpeg

    return imageio_ffmpeg.get_ffmpeg_exe()
