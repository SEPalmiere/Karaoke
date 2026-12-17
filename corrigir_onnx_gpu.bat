@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
rem Reinstala um ONNX Runtime unico e compativel (GPU CUDA 12 ou CPU, conforme a instalacao) e testa.
set "MODO=auto"
if exist ".venv\modo.txt" set /p MODO=<".venv\modo.txt"
".venv\Scripts\python.exe" instalador.py --so-onnx --modo %MODO%
if /I not "%~1"=="nopause" pause
