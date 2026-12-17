"""合成：静态帧 + 每段配音 -> 严格对齐的 MP4（画面不抖动，音画不漂移）。"""
from __future__ import annotations

import shutil
import subprocess
import tempfile
from pathlib import Path

import config


def _probe_duration(ffmpeg: str, path: str | Path) -> float:
    """Get real audio duration via ffmpeg -i stderr (no ffprobe needed)."""
    proc = subprocess.run([ffmpeg, "-i", str(path)], capture_output=True,
                          text=True, encoding="utf-8", errors="replace")
    for line in proc.stderr.splitlines():
        if "Duration:" in line:
            try:
                hms = line.split("Duration:")[1].split(",")[0].strip().split(":")
                return int(hms[0]) * 3600 + int(hms[1]) * 60 + float(hms[2])
            except (ValueError, IndexError):
                pass
    return 0.0


def compose(frames: list[Path], timings: list[dict], subtitle: Path, out_path: Path) -> Path:
    """Each segment: one still frame + its own mp3 muxed in, then concat.

    Muxing audio per segment (instead of concatenating video and audio streams
    separately) keeps every segment's picture and voice in lock-step, so the
    final frame is never cut off by -shortest.
    """
    ffmpeg = config.ffmpeg_exe()
    out_path.parent.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory() as td:
        td_path = Path(td)
        clips = []
        # 刻意不用 zoompan：对静态帧逐帧重算缩放中心会产生亚像素抖动。
        for i, (frame, t) in enumerate(zip(frames, timings)):
            audio = t["mp3"]
            real_dur = max(_probe_duration(ffmpeg, audio), 0.5)
            clip = td_path / f"clip_{i:03d}.mp4"
            vf = (
                f"scale={config.WIDTH}:{config.HEIGHT}:flags=lanczos,"
                f"fps={config.FPS},format=yuv420p"
            )
            # -loop 1 on the still + mp3 as audio; -shortest cuts video exactly
            # at the mp3 end, so the last spoken character is always preserved.
            cmd = [
                ffmpeg, "-y", "-loop", "1", "-framerate", str(config.FPS), "-i", str(frame),
                "-i", audio,
                "-vf", vf, "-shortest",
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
                "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "160k",
                str(clip),
            ]
            _run(cmd)
            clips.append(clip)

        concat_list = td_path / "concat.txt"
        concat_list.write_text("".join(f"file '{p.as_posix()}'\n" for p in clips), encoding="utf-8")
        merged = td_path / "merged.mp4"
        _run([ffmpeg, "-y", "-f", "concat", "-safe", "0", "-i", str(concat_list),
              "-c", "copy", str(merged)])

        # Windows 盘符冒号会被 ffmpeg 当作滤镜参数分隔符；用临时目录相对路径
        local_sub = td_path / "subtitle.srt"
        shutil.copyfile(subtitle, local_sub)
        sub_size = 36 if config.PORTRAIT else 22
        sub_margin = 320 if config.PORTRAIT else 28
        sub_filter = (
            f"subtitles=subtitle.srt:force_style='FontName=Microsoft YaHei,"
            f"FontSize={sub_size},PrimaryColour=&H00FFFFFF,OutlineColour=&H00000000,"
            f"BorderStyle=1,Outline=2,Shadow=0,MarginV={sub_margin}'"
        )
        _run([
            ffmpeg, "-y", "-i", str(merged),
            "-vf", sub_filter,
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
            "-pix_fmt", "yuv420p", "-c:a", "copy",
            "-movflags", "+faststart", str(out_path),
        ], cwd=td_path)
    return out_path


def _run(cmd: list[str], cwd=None) -> None:
    proc = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg failed: {' '.join(cmd[:4])}\n{proc.stderr[-2000:]}")
