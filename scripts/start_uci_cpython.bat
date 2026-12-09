@echo off
rem UCI engine on the pure-Python reference implementation.
setlocal
call "%~dp0_env.bat" || exit /b 1
set "CHESS_ENGINE=py"
echo [uci] engine=%CHESS_ENGINE% python=%PY%
"%PY%" "%ROOT%\uci_interface.py"
endlocal