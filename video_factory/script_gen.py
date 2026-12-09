"""Generate segmented narration JSON with the local Qwen model (OpenAI-compatible API)."""
from __future__ import annotations

import json
import urllib.error
import urllib.request

import config

SYSTEM_PROMPT = """你是中国象棋引擎的科普解说编剧。输出严格的 JSON（不要 markdown 代码块），格式：
{
  "title": "视频标题（<=30字）",
  "moves": ["g3g4", ...],   // ICCS 走法序列，可为空数组；每段用 after_move 引用第几步之后的棋盘
  "segments": [
    {"text": "口播文案（40~150字，口语化，不要括号舞台提示）", "after_move": 0, "caption": "画面角标（<=18字）"}
  ]
}
规则：
1. 共 4~7 段，整片口播约 90 秒（中文约 4 字/秒）。
2. after_move 必须是 0..moves.length 的整数，且单调递增或相等。
3. moves 必须是严格 4 字符 ICCS：小写字母 a-i + 单个数字 0-9（行号最大是 9，禁止出现 10），如 g3g4 表示 col6,row3 -> col6,row4；h9g7 表示黑马 col7,row9 -> col6,row7。走法须符合开局常识，可用开局示例：g3g4, h9g7, b2e2, h10 是非法的。
4. 文案要贴合"本项目基本使用 Qwen 3.8 27B 4bit 量化模型打造"这个事实，不虚构未验证的棋力数字。
"""


def call_qwen(topic: str, model: str | None = None, base_url: str | None = None,
              api_key: str | None = None, game_moves: list[str] | None = None) -> dict:
    base = (base_url or config.QWEN_BASE_URL).rstrip("/")
    key = api_key if api_key is not None else config.QWEN_API_KEY
    user = f"视频主题：{topic}\n请只输出 JSON。"
    if game_moves:
        user += (
            f"\n\n已有一局引擎自对弈的真实棋谱（{len(game_moves)} 步，ICCS）：\n"
            + " ".join(game_moves)
            + "\n必须逐字复制这段 moves 到 JSON 的 moves 字段（不要改写任何一步）。"
            + "segments 的 after_move 引用这些步数，围绕这盘棋逐段解说（开局/中局/战术/残局）。"
        )
    payload = {
        "model": model or config.QWEN_MODEL,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": user},
        ],
        "temperature": 0.5,
        "max_tokens": 8000,
    }
    headers = {"Content-Type": "application/json"}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    req = urllib.request.Request(
        base + "/chat/completions",
        data=json.dumps(payload).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=config.QWEN_TIMEOUT) as resp:
        data = json.load(resp)
    content = data["choices"][0]["message"]["content"].strip()
    if content.startswith("```"):
        content = content.split("```", 2)[1].strip()
        if content.lower().startswith("json"):
            content = content[4:].strip()
    try:
        return json.loads(content)
    except json.JSONDecodeError:
        # 模型偶发在长中文串中途截断：裁到最后一个完整字段并补齐括号
        import re
        lines = content.splitlines()
        for i in range(len(lines) - 1, -1, -1):
            candidate = "\n".join(lines[: i + 1])
            for suffix in ('"}\n  ]\n}', '"}\n]}', '"}', '', '}', ']}'):
                try:
                    repaired = json.loads(candidate + suffix)
                    if isinstance(repaired, dict) and repaired.get("segments"):
                        return repaired
                except json.JSONDecodeError:
                    continue
        raise ValueError(f"Qwen returned invalid/truncated JSON ({len(content)} chars):\n{content[-400:]}")


def validate_script(script: dict) -> dict:
    if not isinstance(script, dict):
        raise ValueError("Script must be an object")
    moves = script.get("moves", [])
    segments = script.get("segments", [])
    if not isinstance(moves, list) or not isinstance(segments, list) or not segments:
        raise ValueError("Script needs moves[] and non-empty segments[]")
    n = len(moves)
    prev = -1
    for seg in segments:
        k = seg.get("after_move", 0)
        if not isinstance(k, int) or k < 0 or k > n:
            raise ValueError(f"after_move {k} out of range 0..{n}")
        if k < prev:
            raise ValueError("after_move must be non-decreasing")
        prev = k
        if not seg.get("text"):
            raise ValueError("Segment text is empty")
    return script


def load_script(path: str) -> dict:
    with open(path, encoding="utf-8") as f:
        return validate_script(json.load(f))
