@echo off
cd /d "%~dp0"
setlocal
set "PYTHONPATH=e:\works\chess\_deps"
REM Flask/flask-cors 继续用 CPython；引擎版本由 CHESS_ENGINE 决定。
if "%CHESS_ENGINE%"=="" set "CHESS_ENGINE=evalinc"
echo Starting Flask server with CHESS_ENGINE=%CHESS_ENGINE%
"e:\works\stocker\.venv\Scripts\python.exe" chess_server.py
endlocal
pause
