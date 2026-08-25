# scripts/copy_spacy_model.ps1
# Copies the spaCy en_core_web_lg model data next to the PyInstaller exe.
#
# spaCy model package structure:
#   en_core_web_lg/               <- get_package_path() returns this
#     __init__.py
#     meta.json
#     en_core_web_lg-3.8.0/       <- actual model data is HERE
#       config.cfg
#       ner/
#       vocab/
#       ...
#
# spacy.load(path) expects a path that contains config.cfg directly.
# So we must copy the inner en_core_web_lg-3.8.0/ as en_core_web_lg/.

param(
    [string]$DistDir = "build\dist\PII_Redactor",
    [string]$ModelName = "en_core_web_lg"
)

$ErrorActionPreference = "Stop"

Write-Host "Locating spaCy model..."
$pkgPath = (python -c "import spacy.util; print(spacy.util.get_package_path('$ModelName'))").Trim()
if ($LASTEXITCODE -ne 0 -or -not $pkgPath) {
    Write-Error "Could not locate spaCy model $ModelName"
    exit 1
}
Write-Host "Package path: $pkgPath"

# Find the inner model data directory (contains config.cfg)
$innerDir = Get-ChildItem -Path $pkgPath -Directory | Where-Object {
    Test-Path (Join-Path $_.FullName "config.cfg")
} | Select-Object -First 1

if (-not $innerDir) {
    Write-Error "Could not find inner model directory with config.cfg under $pkgPath"
    exit 1
}

$modelSrc = $innerDir.FullName
$modelDst = Join-Path $DistDir $ModelName

Write-Host "Inner model dir: $modelSrc"
Write-Host "Destination:     $modelDst"

# Remove destination if it exists
if (Test-Path $modelDst) {
    Remove-Item -Recurse -Force $modelDst
}

# Copy inner model data directory contents to destination
New-Item -ItemType Directory -Force -Path $modelDst | Out-Null
Copy-Item -Path "$modelSrc\*" -Destination $modelDst -Recurse -Force

# Verify
$configPath = Join-Path $modelDst "config.cfg"
if (-not (Test-Path $configPath)) {
    Write-Host "Destination contents:"
    Get-ChildItem $modelDst | Select-Object -ExpandProperty Name
    Write-Error "config.cfg not found at $configPath"
    exit 1
}

Write-Host "Model copied successfully. config.cfg verified."
Write-Host "Done."
