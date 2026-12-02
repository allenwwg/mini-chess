@echo off
cd /d "%~dp0"
setlocal
set "CHESS_ENGINE=cython"
echo Starting UCI with CPython + Cython engine
"e:\works\stocker\.venv\Scripts\python.exe" uci_interface.py
endlocal
