@echo off
rem Run the API smoke test. Start the server first:
rem     scripts\start_server.bat
setlocal
call "%~dp0_env.bat" || exit /b 1
echo ============================================================
echo Chinese Chess Server - API Test
echo ============================================================
echo.
echo Make sure the server is running in another window.
echo.
"%PY%" "%ROOT%\tests\test_server.py"
endlocal
pause