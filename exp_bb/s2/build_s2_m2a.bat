@echo off
cd /d "%~dp0"
call "C:\Program Files (x86)\Microsoft Visual Studio\2022\BuildTools\VC\Auxiliary\Build\vcvarsall.bat" x64 >nul 2>&1
if errorlevel 1 (echo [FAIL] vcvarsall not found & exit /b 1)
"e:\works\stocker\.venv\Scripts\python.exe" setup_s2_m2a.py build_ext --inplace
if errorlevel 1 (echo [FAIL] build & exit /b 1)
echo [OK] mini_chess_cy_s2_m2a built
