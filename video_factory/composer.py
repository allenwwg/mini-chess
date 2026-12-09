"""合成：棋盘帧（放大推镜）+ 配音 + 字幕 -> 单个 MP4。"""
from __future__ import annotations

import shutil
import subprocess
import tempfile
from pathlib import Path

import config


def compose(frames: list[Path], timings: list[dict], subtitle: Path, out_path: Path) -> Path:
    """Concat per-segment stills with zoompan; mux sequential audio and subtitles."""
    ffmpeg = config.ffmpeg_exe()
    out_path.parent.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory() as td:
        td_path = Path(td)
        clips = []
        # 每段视频：单张棋盘图 + 该段音频。
        # 刻意不用 zoompan：它对静态帧逐帧重算缩放中心会产生亚像素抖动；
        # 固定 scale 输出，画面完全静止，只在段切换时换棋盘。
        for i, (frame, t) in enumerate(zip(frames, timings)):
            dur = max(t["duration"], 0.5)
            audio = t["mp3"]
            clip = td_path / f"clip_{i:03d}.mp4"
            vf = (
                f"scale={config.WIDTH}:{config.HEIGHT}:flags=lanczos,"
                f"fps={config.FPS},format=yuv420p"
            )
            cmd = [
                ffmpeg, "-y", "-loop", "1", "-i", str(frame), "-i", audio,
                "-vf", vf, "-t", f"{dur:.3f}",
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
                "-pix_fmt", "yuv420p", "-an", str(clip),
            ]
            _run(cmd)
            clips.append(clip)

        concat_list = td_path / "concat.txt"
        concat_list.write_text("".join(f"file '{p.as_posix()}'\n" for p in clips), encoding="utf-8")
        merged = td_path / "merged.mp4"
        _run([ffmpeg, "-y", "-f", "concat", "-safe", "0", "-i", str(concat_list),
              "-c", "copy", str(merged)])

        # 音频：按段顺序拼接，补静音至各段时长（edge-tts 时间戳与音频基本同步）
        audio_list = td_path / "audio.txt"
        audio_list.write_text("".join(f"file '{Path(t['mp3']).as_posix()}'\n" for t in timings), encoding="utf-8")
        audio_merged = td_path / "audio.mp3"
        _run([ffmpeg, "-y", "-f", "concat", "-safe", "0", "-i", str(audio_list),
              "-c", "copy", str(audio_merged)])

        # Windows 盘符冒号会被 ffmpeg 当作滤镜参数分隔符；复制字幕到临时目录用相对路径
        local_sub = td_path / "subtitle.srt"
        shutil.copyfile(subtitle, local_sub)
        _run([
            ffmpeg, "-y", "-i", str(merged), "-i", str(audio_merged),
            "-vf", "subtitles=subtitle.srt:force_style='FontName=Microsoft YaHei,FontSize=22,PrimaryColour=&H00FFFFFF,OutlineColour=&H00000000,BorderStyle=1,Outline=2,Shadow=0,MarginV=28'",
            "-map", "0:v:0", "-map", "1:a:0",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
            "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "160k",
            "-shortest", "-movflags", "+faststart", str(out_path),
        ], cwd=td_path)
    return out_path


def _run(cmd: list[str], cwd=None) -> None:
    proc = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg failed: {' '.join(cmd[:4])}\n{proc.stderr[-2000:]}")
