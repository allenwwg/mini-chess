@echo off
cd /d "%~dp0"
setlocal
set "CHESS_ENGINE=pypy"
"C:\tools\pypy\pypy3.11-v8.0.1-win64\pypy.exe" play_visual.py
endlocal
