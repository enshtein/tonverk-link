@echo off
setlocal

set SCRIPT_DIR=%~dp0
cd /d "%SCRIPT_DIR%"

if exist "%SCRIPT_DIR%\.venv\Scripts\python.exe" (
    set PYTHON_BIN=%SCRIPT_DIR%\.venv\Scripts\python.exe
) else (
    set PYTHON_BIN=python
)

"%PYTHON_BIN%" "%SCRIPT_DIR%\tonverk_link.py"
set STATUS=%ERRORLEVEL%

if not "%STATUS%"=="0" (
    echo.
    echo tonverk-link exited with status %STATUS%
    pause
)

exit /b %STATUS%

