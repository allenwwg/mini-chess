@echo off
cd /d "%~dp0"
setlocal
set "PYTHONPATH=e:\works\chess\_deps"
set "CHESS_ENGINE=cpython"
echo Starting Flask server with CPython + pure Python engine
"e:\works\stocker\.venv\Scripts\python.exe" chess_server.py
endlocal
pause
