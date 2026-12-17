@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0.."

set "PY=E:\works\stocker\.venv\Scripts\python.exe"
if not exist "%PY%" (
  echo [ERROR] Python not found: %PY%
  pause
  exit /b 1
)

:menu
set "CHAT_ROOM=default"
set "CHAT_ROI=390,86,360,650"
set "CHAT_CONF=0.45"
set "CHAT_INTERVAL=0.6"
set "GIFT_ROOM=default"
set "GIFT_ROI=18,86,340,310"
set "GIFT_CONF=0.45"
set "GIFT_INTERVAL=1.2"
set "RANK_ROOM=default"
set "RANK_ROI=18,465,340,300"
set "RANK_CONF=0.45"
set "RANK_INTERVAL=2.0"
set "ENABLE_CHAT=1"
set "ENABLE_GIFT=1"
set "ENABLE_RANK=1"
if exist tools\ocr_chat_config.bat call tools\ocr_chat_config.bat
if exist tools\ocr_gift_config.bat call tools\ocr_gift_config.bat
if exist tools\ocr_rank_config.bat call tools\ocr_rank_config.bat
if exist tools\ocr_enable_config.bat call tools\ocr_enable_config.bat
set "CHAT_STATE=OFF"
set "GIFT_STATE=OFF"
set "RANK_STATE=OFF"
if "%ENABLE_CHAT%"=="1" set "CHAT_STATE=ON"
if "%ENABLE_GIFT%"=="1" set "GIFT_STATE=ON"
if "%ENABLE_RANK%"=="1" set "RANK_STATE=ON"

cls
echo ============================================================
echo  Chess Live OCR - Triple Profile Menu
echo ------------------------------------------------------------
echo  CHAT [%CHAT_STATE%] room=%CHAT_ROOM% roi=%CHAT_ROI% conf=%CHAT_CONF% interval=%CHAT_INTERVAL%
echo  GIFT [%GIFT_STATE%] room=%GIFT_ROOM% roi=%GIFT_ROI% conf=%GIFT_CONF% interval=%GIFT_INTERVAL%
echo  RANK [%RANK_STATE%] room=%RANK_ROOM% roi=%RANK_ROI% conf=%RANK_CONF% interval=%RANK_INTERVAL%
echo ------------------------------------------------------------
echo   1. Start CHAT only
echo   2. Start GIFT only
echo   3. Start RANK only
echo   4. Start ENABLED OCR windows  ^<- recommended
echo   5. Pick CHAT ROI in browser
echo   6. Pick GIFT ROI in browser
echo   7. Pick RANK ROI in browser
echo   8. Open ROI previews
echo   9. Open OCR status board
echo   A. Toggle CHAT enable   ^(currently %ENABLE_CHAT%^)
echo   B. Toggle GIFT enable   ^(currently %ENABLE_GIFT%^)
echo   C. Toggle RANK enable   ^(currently %ENABLE_RANK%^)
echo   0. Exit
echo ============================================================
set "CHOICE="
set /p "CHOICE=Choose [0-9/A/B/C]: "

if "%CHOICE%"=="1" goto start_chat
if "%CHOICE%"=="2" goto start_gift
if "%CHOICE%"=="3" goto start_rank
if "%CHOICE%"=="4" goto start_enabled
if "%CHOICE%"=="5" goto pick_chat
if "%CHOICE%"=="6" goto pick_gift
if "%CHOICE%"=="7" goto pick_rank
if "%CHOICE%"=="8" goto previews
if "%CHOICE%"=="9" goto status
if /I "%CHOICE%"=="A" goto toggle_chat
if /I "%CHOICE%"=="B" goto toggle_gift
if /I "%CHOICE%"=="C" goto toggle_rank
if "%CHOICE%"=="0" exit /b 0
echo Invalid choice.
pause
goto menu

:pick_chat
start "" http://127.0.0.1:5000/roi_picker?profile=chat
echo After saving in browser, come back and press Enter.
pause
goto menu

:pick_gift
start "" http://127.0.0.1:5000/roi_picker?profile=gift
echo After saving in browser, come back and press Enter.
pause
goto menu

:pick_rank
start "" http://127.0.0.1:5000/roi_picker?profile=rank
echo After saving in browser, come back and press Enter.
pause
goto menu

:start_chat
cls
echo Starting CHAT OCR: room=%CHAT_ROOM% roi=%CHAT_ROI% conf=%CHAT_CONF% interval=%CHAT_INTERVAL%
"%PY%" tools\ocr_danmaku.py --profile chat --roi %CHAT_ROI% --room %CHAT_ROOM% --conf %CHAT_CONF% --interval %CHAT_INTERVAL%
pause
goto menu

:start_gift
cls
echo Starting GIFT OCR: room=%GIFT_ROOM% roi=%GIFT_ROI% conf=%GIFT_CONF% interval=%GIFT_INTERVAL%
"%PY%" tools\ocr_danmaku.py --profile gift --roi %GIFT_ROI% --room %GIFT_ROOM% --conf %GIFT_CONF% --interval %GIFT_INTERVAL%
pause
goto menu

:start_rank
cls
echo Starting RANK OCR: room=%RANK_ROOM% roi=%RANK_ROI% conf=%RANK_CONF% interval=%RANK_INTERVAL%
"%PY%" tools\ocr_danmaku.py --profile rank --roi %RANK_ROI% --room %RANK_ROOM% --conf %RANK_CONF% --interval %RANK_INTERVAL%
pause
goto menu

:start_enabled
cls
set "STARTED=0"
if "%ENABLE_CHAT%"=="1" (
  echo Starting CHAT OCR ...
  start "Chat OCR" "%PY%" tools\ocr_danmaku.py --profile chat --roi %CHAT_ROI% --room %CHAT_ROOM% --conf %CHAT_CONF% --interval %CHAT_INTERVAL%
  set "STARTED=1"
)
if "%ENABLE_GIFT%"=="1" (
  echo Starting GIFT OCR ...
  start "Gift OCR" "%PY%" tools\ocr_danmaku.py --profile gift --roi %GIFT_ROI% --room %GIFT_ROOM% --conf %GIFT_CONF% --interval %GIFT_INTERVAL%
  set "STARTED=1"
)
if "%ENABLE_RANK%"=="1" (
  echo Starting RANK OCR ...
  start "Rank OCR" "%PY%" tools\ocr_danmaku.py --profile rank --roi %RANK_ROI% --room %RANK_ROOM% --conf %RANK_CONF% --interval %RANK_INTERVAL%
  set "STARTED=1"
)
if "%STARTED%"=="0" echo No OCR profile is enabled. Use A/B/C to enable one.
echo.
echo Keep 直播伴侣 and the selected message areas visible.
pause
goto menu

:toggle_chat
if "%ENABLE_CHAT%"=="1" (set "ENABLE_CHAT=0") else (set "ENABLE_CHAT=1")
call :save_enable
goto menu

:toggle_gift
if "%ENABLE_GIFT%"=="1" (set "ENABLE_GIFT=0") else (set "ENABLE_GIFT=1")
call :save_enable
goto menu

:toggle_rank
if "%ENABLE_RANK%"=="1" (set "ENABLE_RANK=0") else (set "ENABLE_RANK=1")
call :save_enable
goto menu

:save_enable
> tools\ocr_enable_config.bat echo set "ENABLE_CHAT=%ENABLE_CHAT%"
>> tools\ocr_enable_config.bat echo set "ENABLE_GIFT=%ENABLE_GIFT%"
>> tools\ocr_enable_config.bat echo set "ENABLE_RANK=%ENABLE_RANK%"
echo Saved enable config: CHAT=%ENABLE_CHAT% GIFT=%ENABLE_GIFT% RANK=%ENABLE_RANK%
pause
goto :eof

:previews
if exist tools\roi_chat.png start "" tools\roi_chat.png
if exist tools\roi_gift.png start "" tools\roi_gift.png
if exist tools\roi_rank.png start "" tools\roi_rank.png
if not exist tools\roi_chat.png if not exist tools\roi_gift.png if not exist tools\roi_rank.png (
  echo No previews yet. Use menu 5/6/7 first.
  pause
)
goto menu

:status
start "" http://127.0.0.1:5000/ocr_status
echo Opened OCR status board in browser.
pause
goto menu
