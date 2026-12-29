[CmdletBinding()]
param(
    [ValidateSet("gui", "cli")]
    [string]$Mode = "gui",
    [switch]$Doctor,
    [switch]$Recreate,
    [switch]$Detach,
    [switch]$ShowEnvironment,
    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]]$ForwardArgs
)

$ErrorActionPreference = "Stop"
$Root = $PSScriptRoot
$VenvDir = Join-Path $Root ".venv"
$VenvPython = Join-Path $VenvDir "Scripts\python.exe"
$VenvPythonw = Join-Path $VenvDir "Scripts\pythonw.exe"
$SourceDir = Join-Path $Root "src"

function Test-PythonRuntime {
    param([string]$PythonPath)
    if ([string]::IsNullOrWhiteSpace($PythonPath) -or -not (Test-Path -LiteralPath $PythonPath -PathType Leaf)) {
        return $false
    }
    $probe = "import sys, sqlite3, tkinter; raise SystemExit(0 if sys.version_info >= (3, 10) else 2)"
    $oldErrorAction = $ErrorActionPreference
    try {
        $ErrorActionPreference = "Continue"
        & $PythonPath -c $probe
        Write-Verbose "Python probe exit code ${LASTEXITCODE}: $PythonPath"
        return ($LASTEXITCODE -eq 0)
    }
    catch {
        Write-Verbose "Python probe failed: $($_.Exception.Message)"
        return $false
    }
    finally {
        $ErrorActionPreference = $oldErrorAction
    }
}

function Resolve-PythonExecutable {
    param([string]$Command, [string[]]$Prefix = @())
    $commandInfo = Get-Command $Command -ErrorAction SilentlyContinue
    if (-not $commandInfo) {
        return $null
    }
    if ($commandInfo.Source -and $commandInfo.Source -match "\\Microsoft\\WindowsApps\\python3?\.exe$") {
        return $null
    }
    $probeArgs = @($Prefix + @("-c", "import sys; print(sys.executable)"))
    $oldErrorAction = $ErrorActionPreference
    try {
        $ErrorActionPreference = "Continue"
        $lines = @(& $Command @probeArgs)
        if ($LASTEXITCODE -ne 0 -or $lines.Count -eq 0 -or [string]::IsNullOrWhiteSpace($lines[0])) {
            return $null
        }
    }
    catch {
        return $null
    }
    finally {
        $ErrorActionPreference = $oldErrorAction
    }
    $resolved = $lines[0].Trim()
    if ($resolved -match "\\Microsoft\\WindowsApps\\python3?\.exe$") {
        return $null
    }
    return $resolved
}

if ($Recreate -and (Test-Path -LiteralPath $VenvDir)) {
    $resolvedVenv = (Resolve-Path -LiteralPath $VenvDir).Path
    if ($resolvedVenv -ne (Join-Path $Root ".venv")) {
        throw "Refusing to remove unexpected environment path: $resolvedVenv"
    }
    Remove-Item -LiteralPath $resolvedVenv -Recurse -Force
    Write-Host "Removed existing .venv"
}

$candidates = New-Object System.Collections.Generic.List[string]
if ($env:UMA_PYTHON) {
    $candidates.Add($env:UMA_PYTHON)
}
if (-not $Recreate -and (Test-Path -LiteralPath $VenvPython -PathType Leaf)) {
    $candidates.Add($VenvPython)
}

$searchPatterns = @()
if ($env:APPDATA) {
    $searchPatterns += Join-Path $env:APPDATA "uv\python\cpython-*-windows-x86_64-none\python.exe"
}
if ($env:LOCALAPPDATA) {
    $searchPatterns += Join-Path $env:LOCALAPPDATA "Programs\Python\Python*\python.exe"
    $searchPatterns += Join-Path $env:LOCALAPPDATA "uv\python\cpython-*-windows-x86_64-none\python.exe"
}
if ($env:ProgramFiles) {
    $searchPatterns += Join-Path $env:ProgramFiles "Python*\python.exe"
}
foreach ($pattern in $searchPatterns) {
    Get-ChildItem -Path $pattern -File -ErrorAction SilentlyContinue |
        Sort-Object FullName -Descending |
        ForEach-Object { $candidates.Add($_.FullName) }
}

$pyLauncher = Resolve-PythonExecutable -Command "py" -Prefix @("-3")
if ($pyLauncher) { $candidates.Add($pyLauncher) }
$pythonCommand = Resolve-PythonExecutable -Command "python"
if ($pythonCommand) { $candidates.Add($pythonCommand) }

$basePython = $null
foreach ($candidate in ($candidates | Select-Object -Unique)) {
    Write-Verbose "Testing Python candidate: $candidate"
    if (Test-PythonRuntime -PythonPath $candidate) {
        $basePython = $candidate
        break
    }
}

if (-not $basePython) {
    throw "No usable Python 3.10+ runtime with tkinter and sqlite3 was found. Set UMA_PYTHON to python.exe, or install Python 3.10+ and run start.ps1 again."
}

$Python = $basePython
if (-not (Test-Path -LiteralPath $VenvPython -PathType Leaf) -or $Recreate) {
    Write-Host "Creating isolated source environment at $VenvDir"
    & $basePython -m venv --without-pip $VenvDir
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $VenvPython -PathType Leaf)) {
        throw "Failed to create .venv from $basePython"
    }
    $Python = $VenvPython
}
elseif ($basePython -ne $VenvPython) {
    $Python = $VenvPython
}

if (-not (Test-PythonRuntime -PythonPath $Python)) {
    throw "The selected environment $Python cannot import tkinter and sqlite3. Run start.ps1 -Recreate after setting UMA_PYTHON to a complete Python 3.10+ installation."
}

$env:PYTHONUTF8 = "1"
$env:PYTHONIOENCODING = "utf-8"
$env:UMA_ASSISTANT_SOURCE_ROOT = $Root
if ($env:PYTHONPATH) {
    $env:PYTHONPATH = "$SourceDir;$($env:PYTHONPATH)"
} else {
    $env:PYTHONPATH = $SourceDir
}

if ($ShowEnvironment) {
    $version = & $Python -c "import sys; print(sys.version.split()[0])"
    Write-Host "Source root : $Root"
    Write-Host "Python      : $Python"
    Write-Host "Version     : $version"
    Write-Host "PYTHONPATH  : $env:PYTHONPATH"
    exit 0
}

if ($Doctor) {
    $Mode = "cli"
    $ForwardArgs = @("doctor")
}

Push-Location $Root
try {
    if ($Mode -eq "cli") {
        if (-not $ForwardArgs -or $ForwardArgs.Count -eq 0) {
            $ForwardArgs = @("--help")
        }
        & $Python -m uma_assistant @ForwardArgs
        exit $LASTEXITCODE
    }

    $moduleArgs = @("-m", "uma_assistant")
    if ($ForwardArgs -and $ForwardArgs.Count -gt 0) {
        $moduleArgs += $ForwardArgs
    } else {
        $moduleArgs += "ui"
    }

    if ($Detach) {
        $windowed = if (Test-Path -LiteralPath $VenvPythonw -PathType Leaf) { $VenvPythonw } else { $Python }
        Start-Process -FilePath $windowed -ArgumentList $moduleArgs -WorkingDirectory $Root | Out-Null
        exit 0
    }

    & $Python @moduleArgs
    exit $LASTEXITCODE
}
finally {
    Pop-Location
}
