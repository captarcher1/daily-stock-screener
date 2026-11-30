@echo off
setlocal
REM ==========================================================
REM  start_dashboard.bat
REM  Starts the Daily Stock Screener dashboard (dashboard.py) in
REM  the background if it is not already running. Safe to run at
REM  logon or more than once. Open http://localhost:5058 (or
REM  http://<this-PC-Tailscale-name>:5058 from your phone).
REM  Uses the project's virtual environment (.venv).
REM ==========================================================
set PROJECT_DIR=%~dp0
set PROJECT_DIR=%PROJECT_DIR:~0,-1%
set PYTHON_EXE=%PROJECT_DIR%\.venv\Scripts\python.exe
set PYTHONPATH=
set PYTHONWARNINGS=ignore::FutureWarning:pandas

if not exist "%PYTHON_EXE%" (
    echo ERROR: Python not found at %PYTHON_EXE% - create the .venv (uv venv .venv) and install requirements.txt (uv pip install --python .venv\Scripts\python.exe -r requirements.txt).
    exit /b 1
)
if not exist "%PROJECT_DIR%\logs" mkdir "%PROJECT_DIR%\logs"
cd /d "%PROJECT_DIR%"

"%PYTHON_EXE%" dashboard.py --check >nul 2>&1
if %ERRORLEVEL%==0 (
    echo Dashboard is already running: http://localhost:5058
    exit /b 0
)

start "Daily Stock Screener Dashboard" /MIN "%PYTHON_EXE%" dashboard.py
timeout /t 2 /nobreak >nul
"%PYTHON_EXE%" dashboard.py --check >nul 2>&1
if %ERRORLEVEL%==0 (
    echo Dashboard started: http://localhost:5058
    exit /b 0
)
echo WARNING: the dashboard did not start. Run "%PYTHON_EXE% dashboard.py" in a console to see the error.
exit /b 1
