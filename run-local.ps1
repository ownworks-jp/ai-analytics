# Claude Codeを裏で使って、このPCだけで動かす。止めるときは Ctrl+C
$ErrorActionPreference = "Stop"
$venv = "$env:LOCALAPPDATA\ai-analytics-demo\venv"   # 仮想環境と記録は、このフォルダの外に置く
$python = "$venv\Scripts\python.exe"
if (-not (Test-Path $python)) { python -m venv $venv }
& $python -m pip install -q --disable-pip-version-check -r "$PSScriptRoot\requirements.txt"
if ($LASTEXITCODE -ne 0) { throw "pip install failed" }
$env:LLM_MODE = "claude_code"
if (-not $env:CLAUDE_MODELS) { $env:CLAUDE_MODELS = "claude-opus-5-6,claude-sonnet-5-6,claude-haiku-5-5" }   # 質問画面で選べるモデル
$env:AUTH_MODE = "local"   # ログインなし。下の 127.0.0.1 は変えない
$env:STORE_MODE = "sqlite"
$env:SQLITE_PATH = "$env:LOCALAPPDATA\ai-analytics-demo\history.db"
Set-Location $PSScriptRoot
Write-Host "http://localhost:8095"
& $python -B -m uvicorn app.main:app --host 127.0.0.1 --port 8095
