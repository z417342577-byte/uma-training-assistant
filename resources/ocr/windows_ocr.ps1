param(
    [switch]$Server
)

$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"

if (-not $Server) {
    [Console]::Error.WriteLine("windows_ocr.ps1 must be started with -Server")
    exit 2
}
$utf8 = [Text.UTF8Encoding]::new($false)
[Console]::InputEncoding = $utf8
[Console]::OutputEncoding = $utf8

Add-Type -AssemblyName System.Drawing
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

$script:OcrEngines = @{}

function Get-OcrEngine {
    param([string]$Language)
    if ($script:OcrEngines.ContainsKey($Language)) {
        return $script:OcrEngines[$Language]
    }
    $availableLanguage = [Windows.Media.Ocr.OcrEngine]::AvailableRecognizerLanguages |
        Where-Object { $_.LanguageTag -ieq $Language -or $_.LanguageTag -like "$Language-*" } |
        Select-Object -First 1
    if ($null -eq $availableLanguage) {
        throw "OCR language is unavailable: $Language"
    }
    $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($availableLanguage)
    if ($null -eq $engine) {
        throw "OCR language is unavailable: $Language"
    }
    $script:OcrEngines[$Language] = $engine
    return $engine
}

function Invoke-OcrRequest {
    param($Request)
    $imagePath = (Resolve-Path -LiteralPath ([string]$Request.image_path)).Path
    $language = if ($null -ne $Request.language -and [string]$Request.language) { [string]$Request.language } else { "ja" }
    $ocrPath = $imagePath
    $temporaryImage = $null
    $sourceImage = $null
    $cropped = $null
    $graphics = $null
    $stream = $null
    $bitmap = $null

    try {
        $crop = @($Request.crop)
        if ($null -ne $Request.crop -and $crop.Count -ge 4) {
            $cropX = [int]$crop[0]
            $cropY = [int]$crop[1]
            $cropWidth = [int]$crop[2]
            $cropHeight = [int]$crop[3]
            $scale = if ($null -ne $Request.scale) { [double]$Request.scale } else { 1.0 }
            if ($cropWidth -gt 0 -and $cropHeight -gt 0) {
                $sourceImage = [System.Drawing.Image]::FromFile($imagePath)
                $targetWidth = [Math]::Max(1, [int][Math]::Round($cropWidth * $scale))
                $targetHeight = [Math]::Max(1, [int][Math]::Round($cropHeight * $scale))
                $cropped = [System.Drawing.Bitmap]::new($targetWidth, $targetHeight)
                $graphics = [System.Drawing.Graphics]::FromImage($cropped)
                $graphics.InterpolationMode = [System.Drawing.Drawing2D.InterpolationMode]::HighQualityBicubic
                $destination = [System.Drawing.Rectangle]::new(0, 0, $targetWidth, $targetHeight)
                $source = [System.Drawing.Rectangle]::new($cropX, $cropY, $cropWidth, $cropHeight)
                $graphics.DrawImage($sourceImage, $destination, $source, [System.Drawing.GraphicsUnit]::Pixel)
                $temporaryImage = Join-Path ([IO.Path]::GetTempPath()) ("uma-ocr-" + [Guid]::NewGuid().ToString("N") + ".png")
                $cropped.Save($temporaryImage, [System.Drawing.Imaging.ImageFormat]::Png)
                $ocrPath = $temporaryImage
            }
        }

        $file = Wait-WinRtOperation ([Windows.Storage.StorageFile]::GetFileFromPathAsync($ocrPath)) ([Windows.Storage.StorageFile])
        $stream = Wait-WinRtOperation ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
        $decoder = Wait-WinRtOperation ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
        $bitmap = Wait-WinRtOperation ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
        $engine = Get-OcrEngine -Language $language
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

        return [ordered]@{
            language = $language
            image_width = [int]$decoder.PixelWidth
            image_height = [int]$decoder.PixelHeight
            lines = $lines
        }
    }
    finally {
        if ($null -ne $bitmap) { $bitmap.Dispose() }
        if ($null -ne $stream) { $stream.Dispose() }
        if ($null -ne $graphics) { $graphics.Dispose() }
        if ($null -ne $cropped) { $cropped.Dispose() }
        if ($null -ne $sourceImage) { $sourceImage.Dispose() }
        if ($temporaryImage -and (Test-Path -LiteralPath $temporaryImage)) {
            Remove-Item -LiteralPath $temporaryImage -Force -ErrorAction SilentlyContinue
        }
    }
}

while ($true) {
    $line = [Console]::In.ReadLine()
    if ($null -eq $line) {
        break
    }
    if ([string]::IsNullOrWhiteSpace($line)) {
        continue
    }

    $requestId = ""
    try {
        $request = $line | ConvertFrom-Json
        $requestId = [string]$request.id
        $data = Invoke-OcrRequest -Request $request
        $response = [ordered]@{}
        $response["id"] = $requestId
        $response["ok"] = $true
        foreach ($key in $data.Keys) {
            $response[$key] = $data[$key]
        }
        [Console]::Out.WriteLine(($response | ConvertTo-Json -Depth 10 -Compress))
        [Console]::Out.Flush()
    }
    catch {
        $message = $_.Exception.Message
        if ([string]::IsNullOrWhiteSpace($message)) {
            $message = [string]$_
        }
        $response = [ordered]@{
            id = $requestId
            ok = $false
            error = $message
        }
        [Console]::Out.WriteLine(($response | ConvertTo-Json -Depth 4 -Compress))
        [Console]::Out.Flush()
    }
}
