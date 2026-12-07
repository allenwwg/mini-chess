@echo off
setlocal
cd /d "%~dp0"
set ZIG=%~dp0tools\zig-x86_64-windows-0.14.1\zig.exe
if not exist "%ZIG%" (
  echo Zig toolchain missing. Download from https://ziglang.org/download/0.14.1/zig-x86_64-windows-0.14.1.zip into tools\
  exit /b 1
)
set FLAGS=-target wasm32-freestanding -O3 -nostdlib -Wl,--no-entry -Wl,--export-memory -Wl,--initial-memory=67108864
"%ZIG%" cc %FLAGS% xq.c -o xq.wasm
if errorlevel 1 exit /b 1
"%ZIG%" cc %FLAGS% xq_r6core.c -o xq_r6core.wasm
if errorlevel 1 exit /b 1
echo built: xq.wasm, xq_r6core.wasm
