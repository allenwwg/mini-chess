@echo off
rem UCI engine on the Cython production build (mini_chess_cy).
setlocal
call "%~dp0_env.bat" || exit /b 1
set "CHESS_ENGINE=cy"
echo [uci] engine=%CHESS_ENGINE% python=%PY%
"%PY%" "%ROOT%\uci_interface.py"
endlocal