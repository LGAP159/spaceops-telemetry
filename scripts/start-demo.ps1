$ErrorActionPreference = "Stop"

$projectRoot = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $projectRoot

$venvPython = Join-Path $projectRoot ".venv\Scripts\python.exe"
if (-not (Test-Path -LiteralPath $venvPython)) {
    if (Get-Command py -ErrorAction SilentlyContinue) {
        & py -m venv .venv
    } elseif (Get-Command python -ErrorAction SilentlyContinue) {
        & python -m venv .venv
    } else {
        throw "Python 3.11+ não foi encontrado. Instale o Python e reabra o terminal do VS Code."
    }
    if ($LASTEXITCODE -ne 0) { throw "Não foi possível criar o ambiente virtual." }
}

& $venvPython -c "import fastapi, pydantic, sqlalchemy, uvicorn" 2>$null
if ($LASTEXITCODE -ne 0) {
    Write-Host "Instalando as dependências do SpaceOps..." -ForegroundColor Cyan
    & $venvPython -m pip install -e .
    if ($LASTEXITCODE -ne 0) { throw "A instalação falhou. Confira a conexão com a internet e tente novamente." }
}

Write-Host "Abrindo SpaceOps em http://localhost:8000" -ForegroundColor Green
Write-Host "Banco local SQLite: $projectRoot\spaceops.db" -ForegroundColor DarkGray
& $venvPython -m uvicorn spaceops.api:app --app-dir src --reload
