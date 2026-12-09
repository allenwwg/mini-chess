@echo off
rem UCI engine running under PyPy (pure-Python engine, PyPy JIT).
setlocal
call "%~dp0_env.bat" || exit /b 1
if not defined PYPY (
  echo [ERROR] PyPy not found. Set CHESS_PYPY to pypy.exe, or install PyPy.
  exit /b 1
)
set "CHESS_ENGINE=py"
echo [uci] engine=%CHESS_ENGINE% pypy=%PYPY%
"%PYPY%" "%ROOT%\uci_interface.py"
endlocal