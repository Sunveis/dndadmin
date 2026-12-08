@echo off
setlocal
cd /d "%~dp0"
title DND Local Server
echo Starting DND local server...
echo Website: http://localhost:8000/
echo Admin:   http://localhost:8000/admin/
echo API:    http://localhost:8000/api/health
echo.
set DND_HOST=0.0.0.0
where py >nul 2>nul
if not errorlevel 1 goto use_py
where python >nul 2>nul
if not errorlevel 1 goto use_python
echo Python 3.10 or newer was not found.
echo Install Python and enable the Add Python to PATH option.
echo.
pause
exit /b 1

:use_py
py -3 backend\server.py
goto server_finished

:use_python
python backend\server.py

:server_finished
echo.
echo Server stopped.
pause
