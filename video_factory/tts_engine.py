"""edge-tts 配音 + 词级时间戳字幕（无需本地 TTS 模型）。"""
from __future__ import annotations

import asyncio
import subprocess
import time
from pathlib import Path

import edge_tts

import config


def _audio_duration(path: Path) -> float:
    proc = subprocess.run([config.ffmpeg_exe(), "-i", str(path)],
                          capture_output=True, text=True, encoding="utf-8", errors="replace")
    for line in proc.stderr.splitlines():
        if "Duration:" in line:
            try:
                hms = line.split("Duration:")[1].split(",")[0].strip().split(":")
                return int(hms[0]) * 3600 + int(hms[1]) * 60 + float(hms[2])
            except (ValueError, IndexError):
                pass
    return 0.0


async def _synth_one(text: str, voice: str, rate: str, wav_path: Path) -> list[dict]:
    communicate = edge_tts.Communicate(text, voice, rate=rate)
    boundaries: list[dict] = []
    with open(wav_path, "wb") as f:
        async for chunk in communicate.stream():
            if chunk["type"] == "audio":
                f.write(chunk["data"])
            elif chunk["type"] in ("WordBoundary", "SentenceBoundary"):
                boundaries.append({
                    "start": chunk["offset"] / 10_000_000,   # 100ns -> s
                    "end": (chunk["offset"] + chunk["duration"]) / 10_000_000,
                    "text": chunk["text"],
                })
    return boundaries


def synth_segments(segments: list[dict], work_dir: Path, voice: str, rate: str) -> list[dict]:
    """Synthesize each segment to mp3; return timing info (relative seconds)."""
    work_dir.mkdir(parents=True, exist_ok=True)
    out = []
    for i, seg in enumerate(segments):
        mp3 = work_dir / f"seg_{i:03d}.mp3"
        boundaries = None
        for attempt in range(5):
            try:
                boundaries = asyncio.run(_synth_one(seg["text"], voice, rate, mp3))
                break
            except Exception as exc:
                if attempt == 4:
                    raise RuntimeError(f"TTS failed on segment {i} after 5 attempts: {exc}") from exc
                wait = 2 ** attempt
                print(f"      TTS 段 {i+1} 失败({type(exc).__name__})，{wait}s 后重试", flush=True)
                time.sleep(wait)
        duration = max((b["end"] for b in boundaries), default=0.0)
        audio_dur = _audio_duration(mp3) or duration
        out.append({
            "index": i,
            "text": seg["text"],
            "mp3": str(mp3),
            "boundaries": boundaries,
            "duration": duration,
            "audio_duration": audio_dur,
        })
    return out


def _srt_time(sec: float) -> str:
    ms = max(0, int(round(sec * 1000)))
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def write_srt(timings: list[dict], out_path: Path) -> None:
    """One cue per boundary event; timestamps shifted by segment offsets."""
    lines, offset, cue, last_end = [], 0.0, 1, 0.0
    for t in timings:
        for b in t["boundaries"]:
            start = max(offset + b["start"], last_end)
            end = max(offset + b["end"], start + 0.2)
            lines.extend([str(cue), f"{_srt_time(start)} --> {_srt_time(end)}", b["text"], ""])
            cue += 1
            last_end = end
        # 段偏移用 mp3 真实时长（与合成器按音频裁画面一致），避免字幕漂移
        offset = max(offset + t.get("audio_duration", t["duration"]), last_end)
    out_path.write_text("\n".join(lines), encoding="utf-8")
