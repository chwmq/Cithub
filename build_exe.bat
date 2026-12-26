@echo off
rem Copyright (c) 2026 CHWMQ
rem GitHub: https://github.com/chwmq
rem Website: https://chwmq.github.io
chcp 65001 >nul
cd /d "%~dp0"
title 重新打包 CITHUB++

set "PY_CMD="
where py >nul 2>nul
if not errorlevel 1 (
  py -3 -c "import tkinter, PyInstaller, PIL" >nul 2>nul
  if not errorlevel 1 set "PY_CMD=py -3"
)
if not defined PY_CMD (
  where python >nul 2>nul
  if not errorlevel 1 (
    python -c "import tkinter, PyInstaller, PIL" >nul 2>nul
    if not errorlevel 1 set "PY_CMD=python"
  )
)
if not defined PY_CMD (
  echo.
  echo   没有找到同时带有 tkinter、PyInstaller 和 Pillow 的 Python。
  echo   请先安装 Python（安装时勾选 tcl/tk 和 Add python.exe to PATH），再执行：
  echo       pip install pyinstaller pillow
  echo.
  pause
  exit /b 1
)

echo [1/2] 由 assets\icon.png 生成图标...
%PY_CMD% tools\make_icon.py
if errorlevel 1 goto :fail

echo [2/2] 打包 exe...
%PY_CMD% -m PyInstaller --noconfirm --clean --onefile --windowed --name "CITHUB++" --icon "%CD%\assets\app.ico" --add-data "%CD%\assets\icon.png;assets" --collect-submodules PIL --workpath "%CD%\build\pyinstaller" --specpath "%CD%\build" --distpath "%CD%\dist" "%CD%\desktop_app.py"
if errorlevel 1 goto :fail

echo.
echo   打包完成：%CD%\dist\CITHUB++.exe
echo.
pause
exit /b 0

:fail
echo.
echo   打包失败，请查看上面的错误信息。
echo.
pause
exit /b 1
