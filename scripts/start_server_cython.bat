@echo off
rem Flask server on the Cython production engine (mini_chess_cy).
setlocal
call "%~dp0_env.bat" || exit /b 1
set "CHESS_ENGINE=cy"
echo [start_server] engine=%CHESS_ENGINE% python=%PY%
"%PY%" "%ROOT%\chess_server.py"
endlocal
pause