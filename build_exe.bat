@echo off
REM MyNet Ping Monitor - .exe banano
REM Ei file ar ping_monitor.py ek folder e rekhe double-click korun.
cd /d "%~dp0"

python --version >nul 2>&1
if errorlevel 1 (
    echo Python pawa jayni. python.org theke install korun, "Add Python to PATH" tick diben.
    pause
    exit /b 1
)

echo PyInstaller install hocche...
python -m pip install --upgrade pyinstaller
if errorlevel 1 (
    echo PyInstaller install hoyni. Internet check korun.
    pause
    exit /b 1
)

echo .exe banano hocche...
python -m PyInstaller --onefile --windowed --name MyNetPingMonitor ping_monitor.py
if errorlevel 1 (
    echo Build hoyni. Upore error dekhun.
    pause
    exit /b 1
)

echo.
echo Hoye geche. exe ache: %~dp0dist\MyNetPingMonitor.exe
explorer "%~dp0dist"
pause
