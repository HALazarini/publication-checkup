@echo off
setlocal
REM ---------------------------------------------------------------------------
REM  Publication Checkup - double-click to run.
REM
REM  Keep this file in the SAME FOLDER as publication_checkup.py.
REM  Your report is saved to your Downloads folder.
REM
REM  Your OpenAlex API key goes in Settings, My details, inside the program.
REM  You can also paste it between the quotes below. A key set here wins.
REM ---------------------------------------------------------------------------

set "OPENALEX_KEY_HERE="
set "MAILTO_HERE="

REM Days preselected in the window. Change to 7, 60, 90, 180 or any number.
set "DAYS=30"

REM ---------------------------------------------------------------------------
cd /d "%~dp0"

if not "%OPENALEX_KEY_HERE%"=="" set "OPENALEX_API_KEY=%OPENALEX_KEY_HERE%"
if not "%MAILTO_HERE%"=="" set "PUBLICATION_CHECKUP_MAILTO=%MAILTO_HERE%"

if not exist "publication_checkup.py" goto nofile

REM Which Python is there?
set "PY="
where py.exe >nul 2>&1
if not errorlevel 1 set "PY=py"
if defined PY goto checkpy
where python.exe >nul 2>&1
if not errorlevel 1 set "PY=python"
if not defined PY goto nopython

:checkpy
REM Checks that Python starts and can draw windows. On a brand new install this
REM is also the moment Python finishes setting itself up, so leave it visible.
echo Starting Publication Checkup...
%PY% -c "import tkinter"
if errorlevel 1 goto nopython

REM Prefer an interpreter that runs without a console window.
set "PYW="
if not "%PY%"=="py" goto trypythonw
where pyw.exe >nul 2>&1
if not errorlevel 1 set "PYW=pyw"
if defined PYW goto launch

:trypythonw
where pythonw.exe >nul 2>&1
if not errorlevel 1 set "PYW=pythonw"
if defined PYW goto launch

REM Nothing windowless: run minimised, so the console is out of the way.
start "" /min %PY% "publication_checkup.py" %DAYS% --gui
goto done

:launch
start "" "%PYW%" "publication_checkup.py" %DAYS% --gui
goto done

:nofile
echo.
echo   publication_checkup.py is not in this folder:
echo   %~dp0
echo.
echo   If you opened this from inside the .zip, extract the .zip first:
echo   right-click it, choose Extract All, and run the copy in the new folder.
echo.
echo   If your browser saved it as "publication_checkup (1).py", rename it.
echo.
pause
exit /b 1

:nopython
echo.
echo   Publication Checkup needs Python, which was not found or did not start.
echo.
echo   1. Install it from  https://www.python.org/downloads/
echo   2. Double-click Publication Checkup.bat again.
echo.
pause
exit /b 1

:done
endlocal
