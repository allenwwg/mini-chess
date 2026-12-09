@echo off
rem ===========================================================================
rem Shared environment. Every scripts\*.bat must first run:
rem     call "%~dp0_env.bat"
rem Available afterwards:
rem   %ROOT%   repo root (absolute, no trailing slash)
rem   %PY%     CPython interpreter (absolute)
rem   %PYPY%   PyPy interpreter (absolute, empty if not installed)
rem
rem Interpreter lookup order -- never hardcode machine-specific paths here:
rem   0. scripts\_local.bat  (git-ignored, per-machine overrides via
rem      CHESS_PYTHON / CHESS_PYPY)
rem   1. %CHESS_PYTHON% / %CHESS_PYPY% from the real environment
rem   2. <repo>\.venv\Scripts\python.exe
rem   3. python / pypy3 / pypy found on PATH
rem
rem The WindowsApps python.exe stub is skipped: it is the Microsoft Store
rem alias, not a real interpreter.
rem
rem If <repo>\_deps exists it is prepended to PYTHONPATH (third-party libs).
rem ===========================================================================

for %%I in ("%~dp0..") do set "ROOT=%%~fI"
if exist "%~dp0_local.bat" call "%~dp0_local.bat"

set "PY="
if defined CHESS_PYTHON (
  if exist "%CHESS_PYTHON%" (
    set "PY=%CHESS_PYTHON%"
  ) else (
    echo [ERROR] CHESS_PYTHON points to a missing file: %CHESS_PYTHON%
    exit /b 1
  )
)
if not defined PY if exist "%ROOT%\.venv\Scripts\python.exe" set "PY=%ROOT%\.venv\Scripts\python.exe"
if not defined PY for /f "delims=" %%P in ('where python 2^>nul ^| findstr /i /v /c:"\WindowsApps\"') do if not defined PY set "PY=%%P"
if not defined PY (
  echo [ERROR] no CPython found. Either:
  echo   - create "%ROOT%\.venv" with a real interpreter, or
  echo   - put  set "CHESS_PYTHON=C:\path\to\python.exe"  in scripts\_local.bat
  exit /b 1
)

set "PYPY="
if defined CHESS_PYPY if exist "%CHESS_PYPY%" set "PYPY=%CHESS_PYPY%"
if not defined PYPY for /f "delims=" %%P in ('where pypy3 2^>nul') do if not defined PYPY set "PYPY=%%P"
if not defined PYPY for /f "delims=" %%P in ('where pypy 2^>nul') do if not defined PYPY set "PYPY=%%P"

if exist "%ROOT%\_deps" set "PYTHONPATH=%ROOT%\_deps;%PYTHONPATH%"
exit /b 0