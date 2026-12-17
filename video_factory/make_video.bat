@echo off
chcp 65001 >nul
setlocal EnableDelayedExpansion

REM ============================================================
REM  抖音视频生成一键脚本 (9:16 竖屏 1080x1920)
REM  用法:
REM    make_video.bat text      "你的文字内容"  [输出名]
REM    make_video.bat textfile  my_article.txt  [输出名]
REM    make_video.bat topic     "视频主题"      [输出名]
REM    make_video.bat selfplay  [输出名]
REM ============================================================

set PY=E:\works\stocker\.venv\Scripts\python.exe
set SCRIPT=%~dp0pipeline.py
set MODE=%~1

REM 抖音竖屏参数
set VIDEO_WIDTH=1080
set VIDEO_HEIGHT=1920
set VIDEO_FPS=24

if "%MODE%"=="" goto usage

if /i "%MODE%"=="text" (
    if "%~2"=="" goto usage
    set NAME=%~3
    if "!NAME!"=="" set NAME=douyin_text
    echo [生成] 文字模式 -^> !NAME!.mp4
    "%PY%" "%SCRIPT%" --text "%~2" --out "%~dp0out\!NAME!.mp4" || goto failed
    goto done
)

if /i "%MODE%"=="textfile" (
    if "%~2"=="" goto usage
    set NAME=%~3
    if "!NAME!"=="" set NAME=douyin_text
    echo [生成] 文本文件模式 -^> !NAME!.mp4
    "%PY%" "%SCRIPT%" --text-file "%~2" --out "%~dp0out\!NAME!.mp4" || goto failed
    goto done
)

if /i "%MODE%"=="topic" (
    if "%~2"=="" goto usage
    set NAME=%~3
    if "!NAME!"=="" set NAME=douyin_topic
    echo [生成] Qwen 主题模式 -^> !NAME!.mp4
    "%PY%" "%SCRIPT%" --topic "%~2" --out "%~dp0out\!NAME!.mp4" || goto failed
    goto done
)

if /i "%MODE%"=="selfplay" (
    set NAME=%~2
    if "!NAME!"=="" set NAME=douyin_selfplay
    echo [生成] 自对弈模式 -^> !NAME!.mp4
    "%PY%" "%SCRIPT%" --selfplay --max-moves 24 --move-time 0.2 --depth 3 --out "%~dp0out\!NAME!.mp4" || goto failed
    goto done
)

:usage
echo.
echo 用法:
echo   make_video.bat text      "你的文字内容"  [输出名]
echo   make_video.bat textfile  my_article.txt  [输出名]
echo   make_video.bat topic     "视频主题"      [输出名]
echo   make_video.bat selfplay  [输出名]
echo.
echo 输出目录: %~dp0out\
goto end

:done
echo.
echo 完成。视频在 out\ 目录。
goto end

:failed
echo.
echo [失败] 生成出错，请查看上方错误信息。
exit /b 1

:end
endlocal
