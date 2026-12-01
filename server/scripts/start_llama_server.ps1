# Start Gemma E4B via llama-server for Prompt Factory Evolve
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root
$Py = "C:\Users\TestBench\AppData\Local\Programs\Python\Python311\python.exe"
if (-not (Test-Path $Py)) { $Py = "python" }

if (-not (Test-Path "$Root\bin\llama-server.exe")) {
  Write-Host "Installing llama-server..."
  & $Py "$Root\scripts\install_llama_server.py"
}

& $Py -c "from prompt_factory.config import load_config; from prompt_factory.llm.server import start_server; import json; print(json.dumps(start_server(load_config()), indent=2))"
