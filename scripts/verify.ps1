$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root
$Python = Join-Path $Root ".venv\Scripts\python.exe"
if (-not (Test-Path -LiteralPath $Python)) { $Python = "python" }
$env:PYTHONPATH = Join-Path $Root "src"
& $Python -m compileall -q src tests
if ($LASTEXITCODE) { throw "语法编译失败" }
& $Python -X utf8 -m unittest discover -s tests -v
if ($LASTEXITCODE) { throw "测试失败" }
