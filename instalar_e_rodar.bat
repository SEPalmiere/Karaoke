@echo off
setlocal EnableExtensions
chcp 65001 >nul
title Palmiere_Karaoke
cd /d "%~dp0"

rem  Uso:  instalar_e_rodar.bat            instala (1a vez) e abre
rem        instalar_e_rodar.bat reinstalar refaz/corrige a instalacao
rem        instalar_e_rodar.bat cpu        instala/reinstala para rodar so em CPU e RAM
rem        instalar_e_rodar.bat gpu        instala/reinstala forcando a GPU NVIDIA

set "VENV=%~dp0.venv"
set "PY=%VENV%\Scripts\python.exe"
set "MARK=%VENV%\.instalado_v4"
set "MODO=auto"
if /I "%~1"=="cpu" set "MODO=cpu"
if /I "%~1"=="gpu" set "MODO=gpu"
if /I "%~1"=="reinstalar" if exist "%MARK%" del "%MARK%"
if /I "%~1"=="cpu" if exist "%MARK%" del "%MARK%"
if /I "%~1"=="gpu" if exist "%MARK%" del "%MARK%"
if not exist "%PY%" if exist "%MARK%" del "%MARK%"
if exist "%MARK%" goto RODAR

echo ============================================================
echo   Palmiere_Karaoke - instalacao (so na primeira vez)
echo   Leva de 15 a 40 min, conforme a internet. Nao feche a janela.
echo ============================================================
if not exist "%~dp0logs" mkdir "%~dp0logs"

rem ---------- 1) Python 3.11 ----------
call :ACHAR_PY
if not defined BASEPY (
  echo Python 3.11 nao encontrado. Instalando...
  where winget >nul 2>nul && winget install -e --id Python.Python.3.11 --scope user --accept-source-agreements --accept-package-agreements
  call :ACHAR_PY
)
if not defined BASEPY (
  echo Baixando o instalador oficial do Python 3.11...
  powershell -NoProfile -ExecutionPolicy Bypass -Command "Invoke-WebRequest -UseBasicParsing -Uri 'https://www.python.org/ftp/python/3.11.9/python-3.11.9-amd64.exe' -OutFile '%TEMP%\py311.exe'"
  if exist "%TEMP%\py311.exe" "%TEMP%\py311.exe" /quiet InstallAllUsers=0 PrependPath=0 Include_launcher=1 Include_test=0
  call :ACHAR_PY
)
if not defined BASEPY (
  echo [ERRO] Nao consegui instalar o Python 3.11. Instale manualmente de https://www.python.org e rode de novo.
  pause & exit /b 1
)
echo Python: %BASEPY%

rem ---------- 2) Microsoft Visual C++ Runtime (exigido pelo PyTorch) ----------
if not exist "%SystemRoot%\System32\vcruntime140_1.dll" (
  echo Instalando o Microsoft Visual C++ Runtime...
  where winget >nul 2>nul && winget install -e --id Microsoft.VCRedist.2015+.x64 --accept-source-agreements --accept-package-agreements
  if not exist "%SystemRoot%\System32\vcruntime140_1.dll" (
    powershell -NoProfile -ExecutionPolicy Bypass -Command "Invoke-WebRequest -UseBasicParsing -Uri 'https://aka.ms/vs/17/release/vc_redist.x64.exe' -OutFile '%TEMP%\vc_redist.x64.exe'"
    if exist "%TEMP%\vc_redist.x64.exe" "%TEMP%\vc_redist.x64.exe" /install /quiet /norestart
  )
)

rem ---------- 3) ambiente virtual ----------
if not exist "%PY%" (
  echo Criando o ambiente virtual...
  "%BASEPY%" -m venv "%VENV%"
  if errorlevel 1 goto ERRO
)

rem ---------- 4) instalacao completa (GPU/CPU, dependencias, ONNX, Ollama, modelos, verificacao) ----------
"%PY%" "%~dp0instalador.py" --modo %MODO%
if errorlevel 1 goto ERRO
echo ok> "%MARK%"
echo.
echo Instalacao concluida!

:RODAR
"%PY%" -c "import pkg_resources" >nul 2>nul || "%PY%" -m pip install -q "setuptools<81"
set "OLLAMA_EXE="
for /f "delims=" %%O in ('where ollama 2^>nul') do if not defined OLLAMA_EXE set "OLLAMA_EXE=%%O"
if not defined OLLAMA_EXE if exist "%LocalAppData%\Programs\Ollama\ollama.exe" set "OLLAMA_EXE=%LocalAppData%\Programs\Ollama\ollama.exe"
if defined OLLAMA_EXE (
  tasklist /FI "IMAGENAME eq ollama.exe" | find /I "ollama.exe" >nul || start "" /min "%OLLAMA_EXE%" serve
)
echo.
echo Iniciando Palmiere_Karaoke em http://127.0.0.1:7865 ...
"%PY%" app.py
pause
exit /b 0

:ERRO
echo.
echo [ERRO] A instalacao nao terminou. O motivo esta em logs\instalacao.log
echo Rode de novo (ele continua de onde parou):  instalar_e_rodar.bat reinstalar
echo Para usar sem placa de video:              instalar_e_rodar.bat cpu
pause
exit /b 1

:ACHAR_PY
set "BASEPY="
if exist "%LocalAppData%\Programs\Python\Python311\python.exe" (set "BASEPY=%LocalAppData%\Programs\Python\Python311\python.exe" & goto :eof)
if exist "%ProgramFiles%\Python311\python.exe" (set "BASEPY=%ProgramFiles%\Python311\python.exe" & goto :eof)
for /f "delims=" %%P in ('py -3.11 -c "import sys;print(sys.executable)" 2^>nul') do set "BASEPY=%%P"
goto :eof
