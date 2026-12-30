param(
    [string]$Version = "0.1.1",
    [string]$BaseUrl = "https://github.com/z417342577-byte/uma-training-assistant/releases/download/v$Version",
    [string]$ManifestUrl = "https://github.com/z417342577-byte/uma-training-assistant/releases/download/v$Version/release-manifest.json",
    [switch]$SkipInstaller
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

$Uv = if ($env:UMA_UV) { $env:UMA_UV } else { (Get-Command uv -ErrorAction SilentlyContinue).Source }
if (-not $Uv) { throw "未找到 uv。请设置 UMA_UV 或先安装 uv。" }
if (-not (Test-Path -LiteralPath (Join-Path $Root "README.md"))) { throw "请从仓库根目录运行构建。" }

& $Uv sync --extra dev --extra build
if ($LASTEXITCODE) { throw "依赖同步失败" }

$Dist = Join-Path $Root "dist"
$Build = Join-Path $Root "build"
$Release = Join-Path $Root "release"
foreach ($Path in @($Dist, $Build, $Release)) {
    $ResolvedParent = Split-Path -Parent $Path
    if ($ResolvedParent -eq $Root) {
        if (Test-Path -LiteralPath $Path) { Remove-Item -LiteralPath $Path -Recurse -Force }
    }
}

& $Uv run pyinstaller --noconfirm --clean --distpath $Dist --workpath (Join-Path $Build "app") "packaging/uma_assistant.spec"
if ($LASTEXITCODE) { throw "主程序构建失败" }
& $Uv run pyinstaller --noconfirm --clean --distpath (Join-Path $Dist "bootstrap") --workpath (Join-Path $Build "bootstrap") "packaging/bootstrap.spec"
if ($LASTEXITCODE) { throw "引导程序构建失败" }

$Python = & $Uv run python -c "import sys; print(sys.executable)"
& $Python "scripts/build_release.py" --artifact-dir (Join-Path $Dist "uma_assistant") --version $Version --base-url $BaseUrl
if ($LASTEXITCODE) { throw "运行时组件清单构建失败" }

if (-not $SkipInstaller) {
    $MakeNsis = (Get-Command makensis -ErrorAction SilentlyContinue).Source
    if (-not $MakeNsis) { throw "未找到 makensis。请安装 NSIS 或使用 -SkipInstaller 只生成运行时包。" }
    & $MakeNsis "/DAPP_VERSION=$Version" "/DMANIFEST_URL=$ManifestUrl" (Join-Path $Root "packaging/installer.nsi")
    if ($LASTEXITCODE) { throw "NSIS 安装包构建失败" }
}

Write-Host "构建完成。发布文件和校验清单位于：$Release"
