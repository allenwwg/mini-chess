@echo off
cd /d "%~dp0"
set "PYTHONPATH=e:\works\chess\_deps"
REM 必须用 CPython：Flask/flask-cors 在 PyPy 下兼容层不可靠。
REM 引擎侧速度靠 UCI 子进程 (start_uci_pypy.bat) 的 PyPy 获得。
"e:\works\stocker\.venv\Scripts\python.exe" chess_server.py
pause
