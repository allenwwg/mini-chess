@echo off
cd /d "%~dp0"
setlocal
set "CHESS_ENGINE=pypy"
echo Starting UCI with PyPy + pure Python engine
"C:\tools\pypy\pypy3.11-v8.0.1-win64\pypy.exe" uci_interface.py
endlocal
