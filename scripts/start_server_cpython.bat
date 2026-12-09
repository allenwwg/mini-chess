@echo off
rem Flask server on the pure-Python reference engine (slowest, used as truth source).
setlocal
call "%~dp0_env.bat" || exit /b 1
set "CHESS_ENGINE=py"
echo [start_server] engine=%CHESS_ENGINE% python=%PY%
"%PY%" "%ROOT%\chess_server.py"
endlocal
pause