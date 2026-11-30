@echo off
setlocal EnableDelayedExpansion

REM ==========================================================
REM  CSP / Credit Spread Screener - Daily Runner
REM  Runs main.py once and logs all output.
REM  Schedule via Windows Task Scheduler for pre-market runs.
REM ==========================================================

REM ==========================================================
REM Configuration
REM ==========================================================
set PROJECT_DIR=%~dp0
set PROJECT_DIR=%PROJECT_DIR:~0,-1%
REM Always use the project's own virtual environment (.venv), so scheduled runs, the dashboard,
REM the tests and the benchmark all use the same package versions.
set PYTHON_EXE=%PROJECT_DIR%\.venv\Scripts\python.exe
set LOG_DIR=%PROJECT_DIR%\logs
set LOG_FILE=%LOG_DIR%\scheduler.log

REM Clear any inherited PYTHONPATH: it would shadow the virtual environment's packages.
set PYTHONPATH=

REM Suppress third-party deprecation noise
set PYTHONWARNINGS=ignore::FutureWarning:pandas

REM ==========================================================
REM Start
REM ==========================================================
call :log "===== Starting CSP Screener Batch Run ====="

REM Verify Python exists
if not exist "%PYTHON_EXE%" (
    call :log "ERROR: Python executable not found: %PYTHON_EXE%"
    call :log "Create the virtual environment: uv venv .venv   then   uv pip install --python .venv\Scripts\python.exe -r requirements.txt"
    exit /b 1
)

call :log "Python executable found: %PYTHON_EXE%"

REM Create logs directory if it does not exist
if not exist "%LOG_DIR%" (
    mkdir "%LOG_DIR%"
    call :log "Created logs directory: %LOG_DIR%"
) else (
    call :log "Logs directory already exists: %LOG_DIR%"
)

REM Change to project root directory
call :log "Changing to project directory: %PROJECT_DIR%"
cd /d "%PROJECT_DIR%"

if errorlevel 1 (
    call :log "ERROR: Failed to change directory to %PROJECT_DIR%"
    exit /b 1
)

call :log "Current directory: %CD%"

REM Display the Python interpreter being used
call :log "Using Python interpreter:"
"%PYTHON_EXE%" -c "import sys; print(sys.executable)" >> "%LOG_FILE%" 2>&1

REM ==========================================================
REM Validate required Python packages
REM ==========================================================
call :log "Validating required Python packages..."
"%PYTHON_EXE%" -c "import finnhub, yfinance, pandas, numpy, requests, openpyxl, dotenv" >> "%LOG_FILE%" 2>&1

if errorlevel 1 (
    call :log "ERROR: One or more required Python packages are missing."
    call :log "Install dependencies using:"
    call :log "  uv pip install --python \"%PYTHON_EXE%\" -r \"%PROJECT_DIR%\requirements.txt\""
    exit /b 1
)

call :log "All required Python packages are available."

REM Time zone data for the NYSE clock (Windows has none unless tzdata is installed)
"%PYTHON_EXE%" -c "import zoneinfo; zoneinfo.ZoneInfo('America/New_York')" >> "%LOG_FILE%" 2>&1
if errorlevel 1 (
    call :log "ERROR: time zone data missing. Run: uv pip install --python \"%PYTHON_EXE%\" tzdata"
    exit /b 1
)

REM ==========================================================
REM Verify .env file exists
REM ==========================================================
if not exist "%PROJECT_DIR%\.env" (
    call :log "WARNING: .env file not found."
    call :log "Copy .env.example to .env and set FINNHUB_API_KEY before running."
    exit /b 1
)

call :log ".env file found."

REM ==========================================================
REM Start the dashboard in the background if it is not already running
REM (best effort: a failure here never blocks the scan)
REM ==========================================================
"%PYTHON_EXE%" "%PROJECT_DIR%\dashboard.py" --check >nul 2>&1
if errorlevel 1 (
    call :log "Starting dashboard in the background (http://localhost:5058) ..."
    start "Daily Stock Screener Dashboard" /MIN "%PYTHON_EXE%" "%PROJECT_DIR%\dashboard.py" --no-browser
) else (
    call :log "Dashboard already running."
)

REM ==========================================================
REM Run the screener
REM ==========================================================
call :log "Launching CSP screener (main.py) ..."
"%PYTHON_EXE%" "%PROJECT_DIR%\main.py" >> "%LOG_FILE%" 2>&1

REM Capture exit code
set EXIT_CODE=%ERRORLEVEL%

if %EXIT_CODE% neq 0 (
    call :log "Screener exited with ERROR code %EXIT_CODE%"
    call :log "Check the log file for details: %LOG_FILE%"
    exit /b %EXIT_CODE%
) else (
    call :log "Screener completed successfully."
)

call :log "===== Batch Run Finished ====="
exit /b 0


:log
set MSG=%~1
echo [%date% %time%] %MSG%
echo [%date% %time%] %MSG%>> "%LOG_FILE%"
exit /b
