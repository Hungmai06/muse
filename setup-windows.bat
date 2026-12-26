@echo off
cd /d "%~dp0"
where py >nul 2>nul
if errorlevel 1 (
 echo Please install Python 3.11 or newer and add it to PATH.
 pause
 exit /b 1
)
py -3 -m venv .venv || goto :error
call .venv\Scripts\activate.bat
python -m pip install -r requirements.txt || goto :error
python -m playwright install chromium || goto :error
if not exist muse-selectors.json copy muse-selectors.example.json muse-selectors.json
echo Setup finished. Run start-windows.bat.
pause
exit /b 0
:error
echo Setup failed. Review the terminal error.
pause
exit /b 1
