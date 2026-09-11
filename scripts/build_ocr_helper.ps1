# Build the bundled Windows OCR helper.
#
# Requires the .NET 8 SDK (https://dotnet.microsoft.com/download/dotnet/8.0).
# The build output lands in
#   tools\ExpeditionWindowsOcr\bin\Release\net8.0-windows10.0.19041.0\win-x64\
# as ExpeditionWindowsOcr.exe, which src\expedition_overlay\ocr.py finds on its
# own. Set "ocr_helper_path" in the config file to use a different build.
#
# For a release build use scripts\build_release.ps1 instead: it publishes the
# helper self-contained so the packaged app needs no .NET runtime.

$ErrorActionPreference = 'Stop'

$projectRoot = Split-Path -Parent $PSScriptRoot
$project = Join-Path $projectRoot 'tools\ExpeditionWindowsOcr\ExpeditionWindowsOcr.csproj'

if (-not (Get-Command dotnet -ErrorAction SilentlyContinue)) {
    throw 'dotnet was not found on PATH. Install the .NET 8 SDK and try again.'
}

dotnet build $project -c Release
if ($LASTEXITCODE -ne 0) {
    throw "dotnet build failed with exit code $LASTEXITCODE."
}

$binRoot = Join-Path $projectRoot 'tools\ExpeditionWindowsOcr\bin\Release'
# Newest first: an older output tree can survive a target-framework or runtime
# identifier change, and reporting a stale exe would hide a broken build.
$helper = Get-ChildItem -Path $binRoot -Filter 'ExpeditionWindowsOcr.exe' -Recurse |
    Sort-Object LastWriteTime -Descending |
    Select-Object -First 1
if ($null -eq $helper) {
    throw "The build finished but ExpeditionWindowsOcr.exe was not found under $binRoot."
}

Write-Host "Helper built: $($helper.FullName)"
Write-Host 'Verify the OCR language pack with:'
Write-Host "  & '$($helper.FullName)' --check en-US"
