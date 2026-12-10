@echo off
setlocal
cd /d "%~dp0.."

if not exist ".venv\Scripts\python.exe" (
  where py >nul 2>nul
  if errorlevel 1 (
    where python >nul 2>nul
    if errorlevel 1 (
      echo Python 3.11 ou superior nao foi encontrado. Instale o Python e reabra o VS Code.
      exit /b 1
    )
    python -m venv .venv
  ) else (
    py -m venv .venv
  )
  if errorlevel 1 exit /b 1
)

".venv\Scripts\python.exe" -c "import fastapi, pydantic, sqlalchemy, uvicorn" >nul 2>nul
if errorlevel 1 (
  echo Instalando dependencias do SpaceOps...
  ".venv\Scripts\python.exe" -m pip install -e .
  if errorlevel 1 exit /b 1
)

echo Abrindo painel em http://localhost:8000
".venv\Scripts\python.exe" -m uvicorn spaceops.api:app --app-dir src --reload
