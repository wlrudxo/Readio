@echo off
setlocal

cd /d "%~dp0"

echo Starting Readio Studio Frontend Development Server...
echo.

if not exist "node_modules" (
    echo node_modules not found. Running npm install...
    call npm install
    if errorlevel 1 (
        echo.
        echo ERROR: npm install failed.
        pause
        exit /b 1
    )
)

if not exist "node_modules\@rollup\rollup-win32-x64-msvc" (
    echo.
    echo Windows Rollup binary is missing. Repairing dependencies with npm install...
    call npm install
    if errorlevel 1 (
        echo.
        echo ERROR: npm install failed while repairing Windows dependencies.
        pause
        exit /b 1
    )
)

echo Working directory: %CD%
echo Command: npm run dev
echo.
echo This window will stay open so you can see any startup errors.
echo Close it manually when finished.
echo.

set AUDIOBOOKMAKER_OPEN_DEVTOOLS=1
cmd /k npm run dev

endlocal
