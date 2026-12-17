"""一键流水线：文案 JSON（或本地 Qwen 生成）-> 棋盘帧 -> TTS -> 字幕 -> MP4。

用法：
  python pipeline.py --script sample_script.json --out out/demo.mp4
  python pipeline.py --topic "用本地量化模型打造中国象棋引擎" --out out/qwen.mp4
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
import tempfile
from pathlib import Path

import config
import board_render
import composer
import script_gen
import selfplay
import text_card
import tts_engine


def main() -> int:
    ap = argparse.ArgumentParser(description="Chess commentary video pipeline")
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--script", help="Narration JSON file")
    src.add_argument("--topic", help="Topic; generate narration via local Qwen")
    src.add_argument("--selfplay", action="store_true", help="Engine self-play -> Qwen narrates the actual game")
    src.add_argument("--text", help="Inline text -> split into segments -> text-card video (no Qwen)")
    src.add_argument("--text-file", help="Text file -> split into segments -> text-card video (no Qwen)")
    ap.add_argument("--out", default="out/video.mp4", help="Output mp4 path")
    ap.add_argument("--voice", default=config.VOICE)
    ap.add_argument("--rate", default=config.RATE)
    ap.add_argument("--model", default=config.QWEN_MODEL, help="Qwen model name (only with --topic)")
    ap.add_argument("--base-url", default=config.QWEN_BASE_URL, help="OpenAI-compatible base URL (only with --topic)")
    ap.add_argument("--api-key", default=config.QWEN_API_KEY, help="API key for Qwen service (only with --topic)")
    ap.add_argument("--keep-work", action="store_true", help="Keep intermediate files")
    ap.add_argument("--max-moves", type=int, default=24, help="Self-play max plies (with --selfplay)")
    ap.add_argument("--move-time", type=float, default=0.2, help="Self-play seconds/move (with --selfplay)")
    ap.add_argument("--depth", type=int, default=3, help="Self-play search depth (with --selfplay)")
    args = ap.parse_args()

    out = Path(args.out).resolve()
    game_moves = None
    if args.selfplay:
        print(f"[0/4] 引擎自对弈 (depth={args.depth}, {args.max_moves} 步)", flush=True)
        game = selfplay.play_game(args.max_moves, args.move_time, args.depth)
        game_moves = game["moves"]
        print(f"      棋谱: {game['ply']} 步 / {game['seconds']}s / 结果={game['result']}", flush=True)
        selfplay.save_game(game, out.with_suffix(".game.json"))

    if args.topic or args.selfplay:
        topic = args.topic or "解说一局由本引擎自对弈产生的中国象棋对局"
        print(f"[1/4] Qwen 生成文案: {topic}", flush=True)
        raw = script_gen.call_qwen(topic, model=args.model, base_url=args.base_url,
                                   api_key=args.api_key, game_moves=game_moves)
        script = script_gen.validate_script(raw)
        if game_moves and script.get("moves") != game_moves:
            print("      强制使用引擎真实棋谱（模型未逐字复制）", flush=True)
            script["moves"] = game_moves
    elif args.text or args.text_file:
        raw_text = args.text if args.text else Path(args.text_file).read_text(encoding="utf-8")
        doc_title, body_text = text_card.extract_title(raw_text)
        parts = text_card.split_text(body_text)
        print(f"[1/4] 文字分段: {len(parts)} 段，标题: {doc_title or '(无)'}", flush=True)
        script = {
            "title": doc_title or "文字解说",
            "moves": [],
            "segments": [{"text": p, "after_move": 0, "caption": ""} for p in parts],
        }
    else:
        print(f"[1/4] 读取文案: {args.script}", flush=True)
        script = script_gen.load_script(args.script)

    text_mode = bool(args.text or args.text_file)
    moves = script.get("moves", [])
    segments = script["segments"]
    states, skipped = ([], []) if text_mode else board_render.build_states(moves, strict=not args.topic)
    if skipped:
        print(f"      跳过非法走法（LLM 生成）: {[moves[i] for i in skipped]}", flush=True)
        skipped_set = set(skipped)
        for seg in segments:
            k = seg.get("after_move", 0)
            seg["after_move"] = k - sum(1 for i in skipped_set if i < k)
    if not text_mode and max(s.get("after_move", 0) for s in segments) >= len(states):
        raise ValueError("after_move exceeds available board states")

    work = Path(tempfile.mkdtemp(prefix="chess_video_")) if not args.keep_work else out.parent / "work"
    work.mkdir(parents=True, exist_ok=True)
    print(f"[2/4] 渲染 {len(segments)} 张{'文字卡片' if text_mode else '棋盘'}帧 -> {work}", flush=True)
    frames = []
    for i, seg in enumerate(segments):
        frame = work / f"frame_{i:03d}.png"
        if text_mode:
            text_card.render_card(seg["text"], i, len(segments), script.get("title", ""), frame)
        else:
            state = states[seg.get("after_move", 0)]
            board_render.render_board(state["board"], state["last_move"], seg.get("caption", ""), frame)
        frames.append(frame)

    print(f"[3/4] edge-tts 配音 + 字幕 ({args.voice})", flush=True)
    timings = tts_engine.synth_segments(segments, work, args.voice, args.rate)
    subtitle = work / "subtitle.srt"
    tts_engine.write_srt(timings, subtitle)

    print(f"[4/4] ffmpeg 合成 -> {out}", flush=True)
    composer.compose(frames, timings, subtitle, out)

    meta = {
        "title": script.get("title", ""),
        "out": str(out),
        "segments": len(segments),
        "moves": len(moves),
        "duration": round(sum(t.get("audio_duration", t["duration"]) for t in timings), 2),
        "game_file": str(out.with_suffix(".game.json")) if args.selfplay else None,
        "frame_mode": "static text-card (no zoompan)" if text_mode else "static chess board (no zoompan)",
        "script": script,
    }
    out.with_suffix(".json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"完成: {out}  ({meta['duration']}s)", flush=True)
    if not args.keep_work:
        shutil.rmtree(work, ignore_errors=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
