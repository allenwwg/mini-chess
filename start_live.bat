@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

rem ---- 自动探测 Python：优先项目 .venv，再 stocker .venv，最后 PATH ----
set "PY="
if exist "%~dp0.venv\Scripts\python.exe" set "PY=%~dp0.venv\Scripts\python.exe"
if not defined PY if exist "E:\works\stocker\.venv\Scripts\python.exe" set "PY=E:\works\stocker\.venv\Scripts\python.exe"
if not defined PY (
  for /f "delims=" %%P in ('where python 2^>nul') do if not defined PY set "PY=%%P"
)
if not defined PY (
  echo [ERROR] 未找到 Python。请先安装并配置依赖：
  echo   pip install flask flask-cors rapidocr_onnxruntime pillow edge-tts
  pause
  exit /b 1
)

set "PORT=5000"
set "ROI_TXT=tools\ocr_all_roi.txt"
set "ROI_DEFAULT=835,198,737,713"

:menu
cls
echo ============================================================
echo   Chess Live  -  一键启动
echo ------------------------------------------------------------
echo   1. 启动（服务 + OCR，整屏一次框选）   ^<- 默认
echo   2. 只启动服务（不开 OCR）
echo   3. 重新框选消息区（评论+礼物+榜单一起框）
echo   4. 三路高级菜单（CHAT/GIFT/RANK 分开框）
echo   0. 退出
echo ============================================================
set "CHOICE="
set /p "CHOICE=选择 [1/2/3/4/0, 回车=1]: "
if "%CHOICE%"=="" goto with_ocr
if "%CHOICE%"=="1" goto with_ocr
if "%CHOICE%"=="2" goto without_ocr
if "%CHOICE%"=="3" goto pick_roi
if "%CHOICE%"=="4" goto advanced
if "%CHOICE%"=="0" exit /b 0
goto menu

:pick_roi
call :ensure_server
start "" http://127.0.0.1:%PORT%/roi_picker?profile=all
echo.
echo 已在浏览器打开框选页：拖框住整个消息区（评论+礼物+榜单），点“保存配置”后回来。
pause
goto menu

:advanced
call tools\start_ocr.bat
goto menu

:with_ocr
set "START_OCR=1"
goto after_menu
:without_ocr
set "START_OCR=0"
goto after_menu

:after_menu
call :ensure_server
echo 打开直播页面 ...
start "" http://127.0.0.1:%PORT%/live
if "%START_OCR%"=="0" goto done

echo 打开 OCR 状态看板 ...
start "" http://127.0.0.1:%PORT%/ocr_status

set "ALL_ROI=%ROI_DEFAULT%"
if exist "%ROI_TXT%" set /p "ALL_ROI=" < "%ROI_TXT%"
echo 启动单路 OCR（profile=all, roi=%ALL_ROI%）...
start "Chess OCR" "%PY%" tools\ocr_danmaku.py --profile all --roi %ALL_ROI% --room default --conf 0.45 --interval 0.6

echo.
echo OCR 已启动。保持 直播伴侣 及消息区在桌面上可见。
echo TTS: 点一下直播页面解锁浏览器音频。
echo 若之前还开着旧的三路 OCR 窗口，请先关掉，避免重复识别。
goto done

:ensure_server
netstat -ano | findstr ":%PORT% " | findstr LISTENING >nul
if not errorlevel 1 (
  echo 服务已在运行。
  goto :eof
)
echo 启动 chess_server.py ...
start "Chess Server" /MIN "%PY%" chess_server.py
echo 等待服务就绪 ...
for /L %%i in (1,1,30) do (
  netstat -ano | findstr ":%PORT% " | findstr LISTENING >nul
  if not errorlevel 1 goto :eof
  timeout /t 1 /nobreak >nul
)
echo [ERROR] 服务未能在端口 %PORT% 启动。
pause
exit /b 1

:done
echo.
echo 完成。
pause
endlocal
