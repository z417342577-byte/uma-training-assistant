param(
    [Parameter(Mandatory = $true)][string]$InputPath,
    [Parameter(Mandatory = $true)][string]$OutputPath,
    [Parameter(Mandatory = $true)][double]$X,
    [Parameter(Mandatory = $true)][double]$Y,
    [Parameter(Mandatory = $true)][double]$Width,
    [Parameter(Mandatory = $true)][double]$Height
)

$ErrorActionPreference = "Stop"
Add-Type -AssemblyName System.Drawing
$source = [System.Drawing.Image]::FromFile((Resolve-Path -LiteralPath $InputPath).Path)
try {
    $left = [Math]::Max(0, [Math]::Min($source.Width - 1, [int][Math]::Round($source.Width * $X)))
    $top = [Math]::Max(0, [Math]::Min($source.Height - 1, [int][Math]::Round($source.Height * $Y)))
    $cropWidth = [Math]::Max(1, [Math]::Min($source.Width - $left, [int][Math]::Round($source.Width * $Width)))
    $cropHeight = [Math]::Max(1, [Math]::Min($source.Height - $top, [int][Math]::Round($source.Height * $Height)))
    $targetDirectory = Split-Path -Parent $OutputPath
    if ($targetDirectory) { New-Item -ItemType Directory -Path $targetDirectory -Force | Out-Null }
    $bitmap = [System.Drawing.Bitmap]::new($cropWidth, $cropHeight)
    $graphics = [System.Drawing.Graphics]::FromImage($bitmap)
    try {
        $destination = [System.Drawing.Rectangle]::new(0, 0, $cropWidth, $cropHeight)
        $sourceRect = [System.Drawing.Rectangle]::new($left, $top, $cropWidth, $cropHeight)
        $graphics.DrawImage($source, $destination, $sourceRect, [System.Drawing.GraphicsUnit]::Pixel)
        $bitmap.Save($OutputPath, [System.Drawing.Imaging.ImageFormat]::Png)
    }
    finally {
        $graphics.Dispose()
        $bitmap.Dispose()
    }
}
finally {
    $source.Dispose()
}
