@echo off
rem Show the full board in the terminal (PyPy recommended, falls back to CPython).
setlocal
call "%~dp0_env.bat" || exit /b 1
set "RUNNER=%PYPY%"
if not defined RUNNER set "RUNNER=%PY%"
set "CHESS_ENGINE=py"
"%RUNNER%" "%ROOT%\play_visual.py"
endlocal