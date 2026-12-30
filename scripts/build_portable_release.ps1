param(
    [Parameter(Mandatory = $true)][string]$PythonHome,
    [string]$Version = "0.1.1",
    [string]$BaseUrl = ".",
    [string]$ManifestUrl = "https://github.com/z417342577-byte/uma-training-assistant/releases/download/v$Version/release-manifest.json"
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

$PythonHome = (Resolve-Path -LiteralPath $PythonHome).Path
$PythonExe = Join-Path $PythonHome "python.exe"
if (-not (Test-Path -LiteralPath $PythonExe)) { throw "PythonHome 缺少 python.exe：$PythonHome" }
$Csc = "C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe"
if (-not (Test-Path -LiteralPath $Csc)) { throw "未找到 Windows .NET Framework C# 编译器：$Csc" }
$ProjectPython = Join-Path $Root ".venv\Scripts\python.exe"
if (-not (Test-Path -LiteralPath $ProjectPython)) { $ProjectPython = $PythonExe }
$CoreProbe = "import numpy, cv2, PIL; raise SystemExit(0)"
& $ProjectPython -c $CoreProbe
if ($LASTEXITCODE) {
    throw "项目虚拟环境缺少核心图像依赖；请先运行 start.ps1 或安装 numpy、opencv-python-headless、pillow"
}
$ProjectSite = Join-Path $Root ".venv\Lib\site-packages"
if (-not (Test-Path -LiteralPath $ProjectSite)) {
    $ProjectSite = Join-Path $PythonHome "Lib\site-packages"
}
if (-not (Test-Path -LiteralPath $ProjectSite)) {
    throw "缺少可打包的 site-packages：$ProjectSite"
}

$NativeDir = Join-Path $Root ".build\native"
$Payload = Join-Path $Root ".build\runtime-payload"
$Release = Join-Path $Root "release"
foreach ($Path in @($NativeDir, $Payload)) {
    if (Test-Path -LiteralPath $Path) {
        $Resolved = (Resolve-Path -LiteralPath $Path).Path
        if (-not $Resolved.StartsWith($Root, [StringComparison]::OrdinalIgnoreCase)) { throw "拒绝清理工作区外路径：$Resolved" }
        Remove-Item -LiteralPath $Resolved -Recurse -Force
    }
    New-Item -ItemType Directory -Path $Path -Force | Out-Null
}
if (Test-Path -LiteralPath $Release) {
    $ResolvedRelease = (Resolve-Path -LiteralPath $Release).Path
    if ($ResolvedRelease -ne (Join-Path $Root "release")) { throw "拒绝清理意外发布目录：$ResolvedRelease" }
    Remove-Item -LiteralPath $ResolvedRelease -Recurse -Force
}
New-Item -ItemType Directory -Path $Release -Force | Out-Null

& $Csc /nologo /optimize+ /target:exe "/out:$NativeDir\uma-bootstrap.exe" /r:System.IO.Compression.dll /r:System.IO.Compression.FileSystem.dll /r:System.Web.Extensions.dll "packaging\native\UmaBootstrap.cs"
if ($LASTEXITCODE) { throw "引导程序编译失败" }
& $Csc /nologo /optimize+ /target:exe "/out:$NativeDir\UmaUninstaller.exe" /r:System.dll "packaging\native\UmaUninstaller.cs"
if ($LASTEXITCODE) { throw "卸载程序编译失败" }
$EscapedVersion = $Version.Replace('\', '\\').Replace('"', '\"')
$EscapedManifest = $ManifestUrl.Replace('\', '\\').Replace('"', '\"')
$BuildInfo = @"
namespace UmaAssistant.Installer
{
    internal static class InstallerBuildInfo
    {
        public const string Version = "$EscapedVersion";
        public const string ManifestUrl = "$EscapedManifest";
    }
}
"@
Set-Content -LiteralPath (Join-Path $NativeDir "InstallerBuildInfo.g.cs") -Value $BuildInfo -Encoding UTF8
& $Csc /nologo /optimize+ /target:exe "/out:$NativeDir\UmaInstaller.exe" /r:System.dll /r:System.Core.dll /r:Microsoft.CSharp.dll "/resource:$NativeDir\uma-bootstrap.exe,UmaBootstrap.exe" "/resource:$NativeDir\UmaUninstaller.exe,UmaUninstaller.exe" "packaging\native\UmaInstaller.cs" (Join-Path $NativeDir "InstallerBuildInfo.g.cs")
if ($LASTEXITCODE) { throw "安装程序编译失败" }

New-Item -ItemType Directory -Path (Join-Path $Payload "python"), (Join-Path $Payload "app") -Force | Out-Null
Get-ChildItem -LiteralPath $PythonHome -Force | Where-Object { $_.Name -notin @('__pycache__') } | ForEach-Object {
    Copy-Item -LiteralPath $_.FullName -Destination (Join-Path $Payload "python") -Recurse -Force
}
$PayloadSite = Join-Path $Payload "python\Lib\site-packages"
New-Item -ItemType Directory -Path $PayloadSite -Force | Out-Null
Get-ChildItem -LiteralPath $ProjectSite -Force | Where-Object {
    $_.Name -notlike '*.whl' -and $_.Name -notlike '*.pth' -and $_.Name -notin @('__pycache__', 'pip', 'setuptools', 'pkg_resources')
} | ForEach-Object {
    Copy-Item -LiteralPath $_.FullName -Destination $PayloadSite -Recurse -Force
}
$env:UMA_SOURCE = Join-Path $Root "src\uma_assistant"
$env:UMA_DEST = Join-Path $Payload "app\uma_assistant"
& $ProjectPython -c "import os, shutil; shutil.copytree(os.environ['UMA_SOURCE'], os.environ['UMA_DEST'], ignore=shutil.ignore_patterns('__pycache__','*.pyc'))"
if ($LASTEXITCODE) { throw "应用源码打包失败" }
$env:UMA_RESOURCES_SOURCE = Join-Path $Root "resources"
$env:UMA_RESOURCES_DEST = Join-Path $Payload "resources"
& $ProjectPython -c "import os, shutil; shutil.copytree(os.environ['UMA_RESOURCES_SOURCE'], os.environ['UMA_RESOURCES_DEST'], ignore=shutil.ignore_patterns('__pycache__','*.pyc'))"
if ($LASTEXITCODE) { throw "内置目录资源打包失败" }
$CatalogAssetsSource = Join-Path $Root "data\catalog-assets"
if (Test-Path -LiteralPath $CatalogAssetsSource) {
    $env:UMA_CATALOG_ASSETS_SOURCE = $CatalogAssetsSource
    $env:UMA_CATALOG_ASSETS_DEST = Join-Path $Payload "data\catalog-assets"
    & $ProjectPython -c "import os, shutil; shutil.copytree(os.environ['UMA_CATALOG_ASSETS_SOURCE'], os.environ['UMA_CATALOG_ASSETS_DEST'], dirs_exist_ok=True)"
    if ($LASTEXITCODE) { throw "本地卡图与马娘头像资源打包失败" }
}

& $ProjectPython "scripts\build_release.py" --artifact-dir $Payload --version $Version --base-url $BaseUrl --relative-urls --executable "python\pythonw.exe" --selftest-file "python\pythonw.exe" --selftest-file "python\Lib\site-packages\numpy\__init__.py" --selftest-file "python\Lib\site-packages\cv2\__init__.py" --selftest-file "python\Lib\site-packages\PIL\__init__.py" --selftest-file "app\uma_assistant\__main__.py" --selftest-file "app\uma_assistant\recognition\image_analysis.py" --selftest-file "resources\catalog\base-catalog.json" --selftest-file "resources\catalog\character-cards.json" --selftest-file "resources\ocr\windows_ocr.ps1" --selftest-file "resources\ocr\convert_to_png.ps1" --selftest-file "resources\ocr\crop_image.ps1" --launch-executable "python\pythonw.exe" --launch-arg=-m --launch-arg uma_assistant --output-dir $Release
if ($LASTEXITCODE) { throw "运行时清单构建失败" }

Copy-Item -LiteralPath (Join-Path $NativeDir "uma-bootstrap.exe") -Destination (Join-Path $Release "UmaBootstrap.exe") -Force
Copy-Item -LiteralPath (Join-Path $NativeDir "UmaInstaller.exe") -Destination (Join-Path $Release "UmaTrainingAssistant-Setup-$Version-x64.exe") -Force

$ReleaseNotesSource = Join-Path $Root "docs\releases\v$Version.md"
if (Test-Path -LiteralPath $ReleaseNotesSource) {
    Copy-Item -LiteralPath $ReleaseNotesSource -Destination (Join-Path $Release "RELEASE_NOTES.md") -Force
}
$ReleaseReadmeSource = Join-Path $Root "docs\releases\README.md"
if (Test-Path -LiteralPath $ReleaseReadmeSource) {
    Copy-Item -LiteralPath $ReleaseReadmeSource -Destination (Join-Path $Release "README.md") -Force
}

$HashTargets = Get-ChildItem -LiteralPath $Release -File | Where-Object { $_.Name -notin @('SHA256SUMS.txt') } | Sort-Object Name
$Lines = foreach ($File in $HashTargets) {
    $Hash = (Get-FileHash -LiteralPath $File.FullName -Algorithm SHA256).Hash.ToLowerInvariant()
    "$Hash  $($File.Name)"
}
Set-Content -LiteralPath (Join-Path $Release "SHA256SUMS.txt") -Value $Lines -Encoding UTF8
Write-Host "便携发布包构建完成：$Release"
