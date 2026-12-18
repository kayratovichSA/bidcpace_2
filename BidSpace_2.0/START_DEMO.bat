@echo off
chcp 65001 >nul
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  py -3 -m venv .venv
  if errorlevel 1 goto :fail
)
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 goto :fail
set BIDSPACE_DEMO=1
echo.
echo BidSpace 2.0: http://127.0.0.1:8000
echo Swagger: http://127.0.0.1:8000/docs
echo Press Ctrl+C to stop.
".venv\Scripts\python.exe" -m uvicorn main:app --host 127.0.0.1 --port 8000
pause
exit /b
:fail
echo Setup failed. Install Python 3.11+ and check internet connection.
pause
exit /b 1
