@echo off
setlocal
rem Opens the SeQUeNCe topology viewer.
rem The first run makes a Python environment in .venv in this folder and
rem installs requirements.txt into it, which takes a few minutes. Later runs
rem open straight away. It installs again whenever requirements.txt changes.

set "here=%~dp0"
set "venv=%here%.venv"
set "venv_python=%here%.venv\Scripts\python.exe"
set "installed=%here%.venv\installed-requirements.txt"
set "probe=import sys, tkinter; sys.exit(not (3, 12) <= sys.version_info[:2] <= (3, 14))"

if not exist "%venv_python%" goto make_venv
"%venv_python%" -c "%probe%" >nul 2>&1 || goto make_venv
fc /b "%here%requirements.txt" "%installed%" >nul 2>&1 || goto install
goto run

:make_venv
call :find_python || goto no_python
if exist "%venv%" echo The Python in .venv doesn't run or isn't 3.12 to 3.14, so .venv is being made again.
echo Setting up Python for the viewer in .venv. This only happens once and takes a few minutes.
%base% -m venv --clear "%venv%" || goto setup_failed

:install
echo Installing the packages in requirements.txt into .venv...
"%venv_python%" -m pip install --disable-pip-version-check -r "%here%requirements.txt" || goto setup_failed
copy /y "%here%requirements.txt" "%installed%" >nul
echo Setup finished. Opening the viewer.

:run
"%venv_python%" "%here%app.py" %*
if errorlevel 1 (
    echo.
    echo The viewer stopped with an error. See README.md in this folder for setup.
    pause
    exit /b 1
)
exit /b 0

:find_python
rem Prefer the py launcher, newest supported version first, then python on PATH.
for %%v in (3.14 3.13 3.12) do (
    py -%%v -c "%probe%" >nul 2>&1 && (
        set "base=py -%%v"
        exit /b 0
    )
)
python -c "%probe%" >nul 2>&1 && (
    set "base=python"
    exit /b 0
)
exit /b 1

:no_python
echo The viewer needs Python 3.12, 3.13 or 3.14 with Tk, and none was found.
echo Install Python 3.14 from https://www.python.org/downloads/windows/
echo or run: winget install Python.Python.3.14
echo The python.org installer includes Tk. Then run start.cmd again.
pause
exit /b 1

:setup_failed
echo.
echo Setting up .venv didn't finish. Check your internet connection and run start.cmd again.
echo README.md in this folder shows how to set it up by hand.
pause
exit /b 1
