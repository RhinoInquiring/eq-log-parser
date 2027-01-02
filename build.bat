@echo off
rem Builds dist\EQ Log Parser.exe. No version in the name: the app updates itself and keeps its name (needs: py -3.13 -m pip install -r requirements.txt pyinstaller)
cd /d "%~dp0"
py -3.13 update.py || exit /b 1
py -3.13 helpdoc.py || exit /b 1
py -3.13 eqlog.py || exit /b 1
py -3.13 link.py || exit /b 1
py -3.13 lookup.py || exit /b 1
py -3.13 epic.py || exit /b 1
py -3.13 overlay.py || exit /b 1
py -3.13 share.py || exit /b 1
py -3.13 mobdb.py || exit /b 1
py -3.13 resume.py || exit /b 1
py -3.13 catalog.py || exit /b 1
py -3.13 quests.py || exit /b 1
py -3.13 factions.py || exit /b 1
py -3.13 aas.py || exit /b 1
py -3.13 raids.py || exit /b 1
py -3.13 itemtab.py || exit /b 1
py -3.13 itemread.py || exit /b 1
py -3.13 spellread.py || exit /b 1
py -3.13 timers.py || exit /b 1
py -3.13 alerts.py || exit /b 1
py -3.13 questalert.py || exit /b 1
py -3.13 search.py || exit /b 1
py -3.13 bankui.py || exit /b 1
py -3.13 -m PyInstaller --noconfirm --onefile --windowed --splash splash.png --name "EQ Log Parser" app.py || exit /b 1
