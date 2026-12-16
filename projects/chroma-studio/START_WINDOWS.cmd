@echo off
setlocal EnableExtensions DisableDelayedExpansion
chcp 65001 >nul
pushd "%~dp0"
if errorlevel 1 goto :error
title Chroma Studio
set "PYTHONUTF8=1"
set "PIP_DISABLE_PIP_VERSION_CHECK=1"
set "VENV_PY=.chroma-env\Scripts\python.exe"
if exist "%VENV_PY%" (
    "%VENV_PY%" -c "import sys, tkinter" >nul 2>&1
    if not errorlevel 1 goto :packages
)
echo Подготовка Chroma Studio. Интернет нужен для первой установки.
call :find_python
if not errorlevel 1 goto :packages
where winget >nul 2>&1
if errorlevel 1 goto :no_python
echo Устанавливаю Python 3.12 для текущего пользователя через WinGet...
winget install --id Python.Python.3.12 --exact --source winget --scope user --accept-package-agreements --accept-source-agreements
call :find_python
if errorlevel 1 goto :no_python

:packages
if exist ".chroma-env\ready-v1" goto :launch
echo Устанавливаю компоненты обработки фото и видео...
"%VENV_PY%" -m pip install --only-binary=:all: -r requirements.txt
if errorlevel 1 goto :error
"%VENV_PY%" -c "from matting import weights; from media import ffmpeg; import tkinter, pillow_heif; weights(); print(ffmpeg())"
if errorlevel 1 goto :error
echo ok> ".chroma-env\ready-v1"

:launch
"%VENV_PY%" app.py %*
if errorlevel 1 goto :error
popd
exit /b 0

:find_python
for %%V in (3.12 3.13 3.11) do (
    py -%%V -c "import sys, tkinter, struct; assert struct.calcsize('P') == 8" >nul 2>&1
    if not errorlevel 1 (
        py -%%V -m venv ".chroma-env"
        if not errorlevel 1 exit /b 0
    )
)
for %%V in (312 313 311) do (
    if exist "%LocalAppData%\Programs\Python\Python%%V\python.exe" (
        "%LocalAppData%\Programs\Python\Python%%V\python.exe" -m venv ".chroma-env"
        if not errorlevel 1 exit /b 0
    )
)
where python >nul 2>&1
if errorlevel 1 exit /b 1
python -c "import sys, tkinter, struct; assert (3,11) <= sys.version_info[:2] <= (3,13) and struct.calcsize('P') == 8" >nul 2>&1
if errorlevel 1 exit /b 1
python -m venv ".chroma-env"
exit /b %errorlevel%

:no_python
echo Установите Python 3.12 x64 с python.org вместе с Tcl/Tk и повторите запуск.
echo Ссылка и подробные шаги есть в INSTRUCTION.html.
goto :error

:error
echo Запуск не завершён. Описание ошибки выше. Инструкция находится в INSTRUCTION.html.
pause
exit /b 1
