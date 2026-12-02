@echo off
cd /d "%~dp0"
if "%~1"=="" (echo usage: build_s2.bat ^<module_name^> & exit /b 1)
call "C:\Program Files (x86)\Microsoft Visual Studio\2022\BuildTools\VC\Auxiliary\Build\vcvarsall.bat" x64 >nul 2>&1
if errorlevel 1 (echo [FAIL] vcvarsall not found & exit /b 1)
"e:\works\stocker\.venv\Scripts\python.exe" setup_s2.py %1 build_ext --inplace
if errorlevel 1 (echo [FAIL] build & exit /b 1)
echo [OK] %1 built
