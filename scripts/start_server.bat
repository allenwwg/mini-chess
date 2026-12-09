@echo off
rem Start the Flask server. Engine is chosen by CHESS_ENGINE (see engine_registry.py);
rem default is the fastest S2 engine. Override before running, e.g.:
rem     set CHESS_ENGINE=py && scripts\start_server.bat
setlocal
call "%~dp0_env.bat" || exit /b 1
if not defined CHESS_ENGINE set "CHESS_ENGINE=evalinc"
echo [start_server] engine=%CHESS_ENGINE% python=%PY%
"%PY%" "%ROOT%\chess_server.py"
endlocal
pause