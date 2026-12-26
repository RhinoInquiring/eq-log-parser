@echo off
rem Builds dist\EQ Log Parser.exe (needs: py -3.13 -m pip install -r requirements.txt pyinstaller)
cd /d "%~dp0"
py -3.13 eqlog.py || exit /b 1
py -3.13 mobdb.py || exit /b 1
py -3.13 catalog.py || exit /b 1
py -3.13 quests.py || exit /b 1
py -3.13 timers.py || exit /b 1
py -3.13 alerts.py || exit /b 1
py -3.13 -m PyInstaller --noconfirm --onefile --windowed --name "EQ Log Parser" app.py
