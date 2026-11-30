@echo off
setlocal
REM Stops the dashboard web server. A scan that is running is NOT stopped.
set PROJECT_DIR=%~dp0
set PROJECT_DIR=%PROJECT_DIR:~0,-1%
set PYTHON_EXE=%PROJECT_DIR%\.venv\Scripts\python.exe
set PYTHONPATH=
cd /d "%PROJECT_DIR%"
"%PYTHON_EXE%" dashboard.py --stop
