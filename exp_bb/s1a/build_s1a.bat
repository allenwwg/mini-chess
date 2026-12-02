@echo off
cd /d "%~dp0"
call "C:\Program Files (x86)\Microsoft Visual Studio\2022\BuildTools\VC\Auxiliary\Build\vcvarsall.bat" x64 >nul 2>&1
if errorlevel 1 (echo [FAIL] vcvarsall not found & exit /b 1)
"e:\works\stocker\.venv\Scripts\python.exe" setup_s1a.py build_ext --inplace
if errorlevel 1 (echo [FAIL] S1a build & exit /b 1)
echo [OK] S1a isolated build
