# chess_video_factory — 中国象棋解说视频自动化流水线

自研薄编排层 + 现成零件：`本地 Qwen（可选）→ 文案 JSON → Pillow 棋盘帧 → edge-tts 配音/词级字幕 → ffmpeg 合成`。不依赖浏览器、不需要系统 ffmpeg，棋盘用引擎走法序列直接绘制。

## 安装

```powershell
& E:\works\stocker\.venv\Scripts\python.exe -m pip install edge-tts imageio-ffmpeg pillow
```

（可按需自建 venv；解释器需 3.10+。项目当前使用 `E:\works\stocker\.venv\Scripts\python.exe` = Python 3.12。）
ffmpeg 由 `imageio-ffmpeg` 提供，无需单独安装。

## 跑通 Demo

```powershell
cd e:\works\chess\video_factory
& E:\works\stocker\.venv\Scripts\python.exe pipeline.py --script sample_script.json --out out\demo.mp4 --keep-work
```

## 用本地 Qwen 生成文案

默认配置已指向 4090D 上的 llama.cpp server（`172.28.8.209:11436/v1`，模型 `qwen38-local`，API Key `qwen38-local`）；可用 `--base-url` / `--model` / `--api-key` 覆盖。

```powershell
& E:\works\stocker\.venv\Scripts\python.exe pipeline.py --topic "用本地量化模型打造中国象棋引擎" --out out\qwen.mp4
```

## 直接给一段文字出片（无需 Qwen / 无需棋谱）

按句号/问号/换行自动拆分（约 45 字一段），每段渲染成静态文字卡片，配 edge-tts 配音 + 字幕 + 合成。画面固定不抖动。

```powershell
# 直接传文字
& E:\works\stocker\.venv\Scripts\python.exe pipeline.py --text "你的文字内容..." --out out\text.mp4

# 或传 UTF-8 文本文件（适合长文）
& E:\works\stocker\.venv\Scripts\python.exe pipeline.py --text-file my_article.txt --out out\text.mp4
```

## 自对弈整局解说（一条命令出片）

引擎自对弈生成真实棋谱 → Qwen 围绕该局逐段解说 → 棋盘帧 + 配音 + 字幕 → MP4。棋谱保存在 `out/xxx.game.json`。

```powershell
& E:\works\stocker\.venv\Scripts\python.exe pipeline.py --selfplay --max-moves 24 --move-time 0.2 --depth 3 --out out\selfplay.mp4
```

**画面无抖动**：刻意不用 zoompan（对静态帧逐帧重算缩放中心会产生亚像素抖动）。每段用固定 `scale` 输出，棋盘完全静止，只在段切换时换局面；逐帧像素比对验证通过。

## 文案 JSON 格式

```json
{
  "title": "标题",
  "moves": ["h3e3", "h9g7"],
  "segments": [
    {"text": "口播文案", "after_move": 0, "caption": "画面角标"}
  ]
}
```

- `moves`：ICCS 走法（`a0` = 引擎 `board[0][0]`），每步会被引擎合法性校验。
- `after_move`：该段画面显示第几步之后的棋盘（0 = 初始），必须非递减。
- 生成后可人工微调 JSON，再重跑 `--script` 出片，全程不需要手动剪辑。

## 文件

| 文件 | 作用 |
|---|---|
| `config.py` | 分辨率/FPS、音色、Qwen 接口、ffmpeg 路径 |
| `board_render.py` | 用 mini_chess 引擎状态 + Pillow 画棋盘，高亮上一手 |
| `script_gen.py` | 本地 Qwen 生成分段 JSON + 结构校验 |
| `tts_engine.py` | edge-tts 配音 + 词级时间戳 SRT |
| `composer.py` | zoompan 推镜 + 拼接 + 烧字幕 + 输出 MP4 |
| `pipeline.py` | 一键编排入口 |

## 下一步

- 片头氛围镜头：用多模态文生视频/文生图生成，作为独立片段插入 concat。
- 音色：换 `CosyVoice2` / `GPT-SoVITS` 做固定主播音色。
- 批量：外层循环多个 script JSON 调 `pipeline.py`。
- 棋谱解说：输入真实对局 PGN/ICCS 序列 + Qwen 逐段解读，自动生成整场解说。
