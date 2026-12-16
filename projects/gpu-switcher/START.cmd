@echo off
setlocal
cd /d "%~dp0"
where py >nul 2>nul
if not errorlevel 1 (
  py -3 app.py
  goto done
)
where python >nul 2>nul
if not errorlevel 1 (
  python app.py
  goto done
)
echo Install Python 3.11+ from https://www.python.org/downloads/windows/
echo Enable "Add Python to PATH", then run START.cmd again.
pause
exit /b 1
:done
if errorlevel 1 pause
endlocal
