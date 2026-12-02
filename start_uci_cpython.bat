@echo off
cd /d "%~dp0"
setlocal
set "CHESS_ENGINE=cpython"
echo Starting UCI with CPython + pure Python engine
"e:\works\stocker\.venv\Scripts\python.exe" uci_interface.py
endlocal
