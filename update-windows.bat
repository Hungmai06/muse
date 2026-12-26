@echo off
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe (
 echo Run setup-windows.bat first if this is a fresh installation.
 pause
 exit /b 1
)
.venv\Scripts\python.exe update-config.py
if errorlevel 1 (
 echo Update failed. Existing data was not removed.
 pause
 exit /b 1
)
echo Update complete. Run start-windows.bat.
pause
