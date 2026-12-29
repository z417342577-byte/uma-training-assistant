param(
    [Parameter(Mandatory = $true)][string]$ImagePath,
    [string]$Language = "ja",
    [int]$CropX = 0,
    [int]$CropY = 0,
    [int]$CropWidth = 0,
    [int]$CropHeight = 0,
    [double]$Scale = 1.0
)

$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
$ImagePath = (Resolve-Path -LiteralPath $ImagePath).Path
$ocrPath = $ImagePath
$temporaryImage = $null

if ($CropWidth -gt 0 -and $CropHeight -gt 0) {
    Add-Type -AssemblyName System.Drawing
    $sourceImage = [System.Drawing.Image]::FromFile($ImagePath)
    try {
        $targetWidth = [Math]::Max(1, [int][Math]::Round($CropWidth * $Scale))
        $targetHeight = [Math]::Max(1, [int][Math]::Round($CropHeight * $Scale))
        $cropped = [System.Drawing.Bitmap]::new($targetWidth, $targetHeight)
        $graphics = [System.Drawing.Graphics]::FromImage($cropped)
        try {
            $graphics.InterpolationMode = [System.Drawing.Drawing2D.InterpolationMode]::HighQualityBicubic
            $destination = [System.Drawing.Rectangle]::new(0, 0, $targetWidth, $targetHeight)
            $source = [System.Drawing.Rectangle]::new($CropX, $CropY, $CropWidth, $CropHeight)
            $graphics.DrawImage($sourceImage, $destination, $source, [System.Drawing.GraphicsUnit]::Pixel)
            $temporaryImage = Join-Path ([IO.Path]::GetTempPath()) ("uma-ocr-" + [Guid]::NewGuid().ToString("N") + ".png")
            $cropped.Save($temporaryImage, [System.Drawing.Imaging.ImageFormat]::Png)
            $ocrPath = $temporaryImage
        }
        finally {
            $graphics.Dispose()
            $cropped.Dispose()
        }
    }
    finally {
        $sourceImage.Dispose()
    }
}

Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Storage.StorageFile, Windows.Storage, ContentType = WindowsRuntime]
$null = [Windows.Storage.FileAccessMode, Windows.Storage, ContentType = WindowsRuntime]
$null = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics.Imaging, ContentType = WindowsRuntime]
$null = [Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType = WindowsRuntime]
$null = [Windows.Globalization.Language, Windows.Globalization, ContentType = WindowsRuntime]

$asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq "AsTask" -and
    $_.IsGenericMethod -and
    $_.GetParameters().Count -eq 1 -and
    $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
})[0]

function Wait-WinRtOperation {
    param($Operation, [Type]$ResultType)
    $method = $asTaskGeneric.MakeGenericMethod($ResultType)
    $task = $method.Invoke($null, @($Operation))
    $task.Wait(-1) | Out-Null
    return $task.Result
}

$file = Wait-WinRtOperation ([Windows.Storage.StorageFile]::GetFileFromPathAsync($ocrPath)) ([Windows.Storage.StorageFile])
$stream = Wait-WinRtOperation ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
$decoder = Wait-WinRtOperation ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
$bitmap = Wait-WinRtOperation ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
$availableLanguage = [Windows.Media.Ocr.OcrEngine]::AvailableRecognizerLanguages | Where-Object { $_.LanguageTag -eq $Language } | Select-Object -First 1
if ($null -eq $availableLanguage) {
    throw "OCR language is unavailable: $Language"
}
$engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($availableLanguage)
if ($null -eq $engine) {
    throw "OCR language is unavailable: $Language"
}
$result = Wait-WinRtOperation ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])

$lines = @()
foreach ($line in $result.Lines) {
    $words = @()
    foreach ($word in $line.Words) {
        $rect = $word.BoundingRect
        $words += [ordered]@{
            text = $word.Text
            x = [double]$rect.X
            y = [double]$rect.Y
            width = [double]$rect.Width
            height = [double]$rect.Height
        }
    }
    $lines += [ordered]@{
        text = $line.Text
        words = $words
    }
}

[ordered]@{
    language = $Language
    image_width = [int]$decoder.PixelWidth
    image_height = [int]$decoder.PixelHeight
    lines = $lines
} | ConvertTo-Json -Depth 8 -Compress

if ($temporaryImage -and (Test-Path -LiteralPath $temporaryImage)) {
    Remove-Item -LiteralPath $temporaryImage -Force -ErrorAction SilentlyContinue
}
