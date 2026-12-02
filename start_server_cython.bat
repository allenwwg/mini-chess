@echo off
cd /d "%~dp0"
setlocal
set "PYTHONPATH=e:\works\chess\_deps"
set "CHESS_ENGINE=cython"
echo Starting Flask server with CPython + Cython engine
"e:\works\stocker\.venv\Scripts\python.exe" chess_server.py
endlocal
pause
