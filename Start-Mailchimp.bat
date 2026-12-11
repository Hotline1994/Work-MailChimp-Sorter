@echo off
setlocal
cd /d "%~dp0"
if not exist "app.py" goto missing
if not exist "index.html" goto missing
py -3 -c "import sys; sys.exit(0 if sys.version_info >= (3,12) else 1)" >nul 2>&1
if not errorlevel 1 goto launcher
python -c "import sys; sys.exit(0 if sys.version_info >= (3,12) else 1)" >nul 2>&1
if not errorlevel 1 goto python
 echo Python 3.12 or newer is required.
 echo Install it from https://www.python.org/downloads/windows/
 echo Then double-click this file again.
 pause
 exit /b 1
:launcher
 echo Starting NEBA Campaign Insights. Keep this window open while using the app.
 py -3 "app.py"
 goto finished
:python
 echo Starting NEBA Campaign Insights. Keep this window open while using the app.
 python "app.py"
:finished
 if not errorlevel 1 exit /b 0
 echo The program stopped with an error. See the message above.
 pause
 exit /b 1
:missing
 echo Keep Start-Mailchimp.bat, app.py and index.html together in the same folder.
 pause
 exit /b 1
