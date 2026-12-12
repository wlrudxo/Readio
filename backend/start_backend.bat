@echo off
setlocal

cd /d "%~dp0.."

set "VENV_PY=%CD%\backend\.venv\Scripts\python.exe"
set "BACKEND_PORT=8710"
rem Native Windows notifications report source-file access-time updates as changes.
rem Polling compares file contents/mtime and avoids reloads caused by test imports.
set "WATCHFILES_FORCE_POLLING=true"

echo Starting Readio Studio Backend...
echo.
echo Working directory: %CD%
if exist "%VENV_PY%" (
  echo Command: "%VENV_PY%" -m uvicorn backend.app.main:app --reload --reload-dir backend/app --reload-exclude backend/tests --timeout-graceful-shutdown 5 --host 127.0.0.1 --port %BACKEND_PORT%
) else (
  echo Backend virtualenv not found: %VENV_PY%
  echo Create it with:
  echo   py -m venv backend\.venv
  echo   backend\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt
)
echo.
echo This window will stay open so you can see backend logs.
echo Close it manually when finished.
echo.

if exist "%VENV_PY%" (
  cmd /k "%VENV_PY%" -m uvicorn backend.app.main:app --reload --reload-dir backend/app --reload-exclude backend/tests --timeout-graceful-shutdown 5 --host 127.0.0.1 --port %BACKEND_PORT%
) else (
  cmd /k
)

endlocal
