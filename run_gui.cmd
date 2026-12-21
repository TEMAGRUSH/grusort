@echo off
rem Запуск графического приложения без консольного окна.
setlocal
set "HERE=%~dp0"
set "PYTHONPATH=%HERE%libs;%PYTHONPATH%"

set "PYW=%LOCALAPPDATA%\Programs\Python\Python312\pythonw.exe"
if not exist "%PYW%" set "PYW=%LOCALAPPDATA%\Programs\Python\Python313\pythonw.exe"
if not exist "%PYW%" set "PYW=%LOCALAPPDATA%\Programs\Python\Python311\pythonw.exe"
if not exist "%PYW%" set "PYW=pythonw.exe"

start "" "%PYW%" "%HERE%gui.py" %*
endlocal
