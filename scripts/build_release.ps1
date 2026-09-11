# Build the installable, self-updating release.
#
# Produces, under Releases\:
#   LogbookLens-<version>-full.nupkg   the update package
#   LogbookLens-win-Setup.exe          the installer for new users
#   LogbookLens-win-Portable.zip       a no-install copy
#
# Prerequisites:
#   .venv with requirements-dev.txt installed
#   the .NET 8 SDK (dotnet publish for the OCR helper)
#   the Velopack CLI: dotnet tool install -g vpk
#
# Usage:
#   powershell -ExecutionPolicy Bypass -File scripts\build_release.ps1
#   ... -SkipTests     skip the test suite (CI already ran it)
#   ... -Upload        publish the release to GitHub after packing
#   ... -Python <path> use another interpreter (CI has no .venv)
#
# -Upload needs a token with "contents: write" on the release repository in
# VPK_TOKEN or GITHUB_TOKEN.

[CmdletBinding()]
param(
    [switch] $SkipTests,
    [switch] $Upload,
    [string] $Python
)

$ErrorActionPreference = 'Stop'

function Invoke-Step {
    param([string] $Name, [scriptblock] $Body)

    Write-Host ""
    Write-Host "==> $Name" -ForegroundColor Cyan
    & $Body
    if ($LASTEXITCODE -ne 0) {
        throw "$Name failed with exit code $LASTEXITCODE."
    }
}

$projectRoot = Split-Path -Parent $PSScriptRoot
Push-Location $projectRoot
try {
    # version.py is the single source of truth, so the package identity can
    # never drift from what the running application reports.
    $versionFile = Join-Path $projectRoot 'src\expedition_overlay\version.py'

    function Read-VersionConstant {
        param([string] $Name)

        $match = Select-String -Path $versionFile -Pattern "^$Name\s*=\s*`"([^`"]+)`""
        if ($null -eq $match) {
            throw "Could not read $Name from $versionFile."
        }
        return $match.Matches[0].Groups[1].Value
    }

    $version = Read-VersionConstant '__version__'
    $repoUrl = Read-VersionConstant 'UPDATE_REPO_URL'
    $appId = Read-VersionConstant 'APP_ID'
    $appTitle = Read-VersionConstant 'APP_NAME'

    # A development machine builds from .venv; a CI runner has the interpreter
    # on PATH instead, so the venv is preferred but not required.
    $python = $Python
    if ([string]::IsNullOrWhiteSpace($python)) {
        $venvPython = Join-Path $projectRoot '.venv\Scripts\python.exe'
        $python = if (Test-Path $venvPython) {
            $venvPython
        }
        elseif (Get-Command python -ErrorAction SilentlyContinue) {
            'python'
        }
        else {
            throw "No interpreter found. Create .venv or pass -Python <path>."
        }
    }

    Write-Host "Packaging $appTitle ($appId) $version" -ForegroundColor Green
    Write-Host "Update channel: $repoUrl"

    foreach ($tool in @('dotnet', 'vpk')) {
        if (-not (Get-Command $tool -ErrorAction SilentlyContinue)) {
            throw "$tool was not found on PATH."
        }
    }

    if ($SkipTests) {
        Write-Host "Skipping tests (-SkipTests)." -ForegroundColor Yellow
    }
    else {
        Invoke-Step 'Tests' { & $python -m pytest -q }
    }

    $publishDir = Join-Path $projectRoot 'tools\ExpeditionWindowsOcr\publish'
    Invoke-Step 'Publishing the OCR helper (self-contained)' {
        dotnet publish tools/ExpeditionWindowsOcr -c Release -r win-x64 `
            --self-contained true -o $publishDir
    }
    $helper = Join-Path $publishDir 'ExpeditionWindowsOcr.exe'
    if (-not (Test-Path $helper)) {
        throw "The publish step finished but $helper is missing."
    }

    Invoke-Step 'Freezing the application (PyInstaller, onedir)' {
        & $python -m PyInstaller expedition_overlay.spec --noconfirm
    }
    $bundle = Join-Path $projectRoot "dist\$appId"
    $launcher = Join-Path $bundle "$appId.exe"
    if (-not (Test-Path $launcher)) {
        throw "The freeze finished but $launcher is missing."
    }

    # expedition_overlay.spec regenerates this icon from the shipped PNG.
    $icon = Join-Path $projectRoot "build\$appId.ico"
    $iconArgs = if (Test-Path $icon) { @('-i', $icon) } else { @() }

    Invoke-Step 'Packing the Velopack release' {
        vpk pack -u $appId -v $version -p $bundle -e "$appId.exe" `
            -o Releases --packTitle $appTitle @iconArgs
    }

    if ($Upload) {
        $token = $env:VPK_TOKEN
        if ([string]::IsNullOrWhiteSpace($token)) {
            $token = $env:GITHUB_TOKEN
        }
        if ([string]::IsNullOrWhiteSpace($token)) {
            throw 'Set VPK_TOKEN or GITHUB_TOKEN to upload a release.'
        }
        Invoke-Step 'Uploading to GitHub Releases' {
            vpk upload github --repoUrl $repoUrl --token $token `
                --publish --tag "v$version" --releaseName "v$version" -o Releases
        }
    }

    Write-Host ""
    Write-Host "Done. Release artifacts:" -ForegroundColor Green
    Get-ChildItem -Path (Join-Path $projectRoot 'Releases') -File |
        Sort-Object Name |
        ForEach-Object { Write-Host "  $($_.Name)  ($([math]::Round($_.Length / 1MB, 1)) MB)" }
}
finally {
    Pop-Location
}
