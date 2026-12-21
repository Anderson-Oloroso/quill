param(
    [string]$Version = $env:QUILL_VERSION
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

$Repo = "Anderson-Oloroso/quill"
$GitUrl = "https://github.com/$Repo.git"
$ApiBase = "https://api.github.com/repos/$Repo/releases"

if ($Version) {
    if ($Version -notmatch '^v?[0-9]+\.[0-9]+\.[0-9]+([.-][0-9A-Za-z]+)*$') {
        throw "Invalid version format '$Version'. Expected SemVer (e.g. v0.2.1 or 0.2.1)."
    }
    if (-not $Version.StartsWith("v")) {
        $Version = "v$Version"
    }
}

function Add-PathEntry {
    param([string]$Dir)
    if ($Dir -and (Test-Path $Dir) -and -not (($env:PATH -split ';') -contains $Dir)) {
        $env:PATH = "$Dir;$env:PATH"
    }
}

# 1. Ensure uv is installed.
if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
    Write-Host "uv not found. Installing uv..." -ForegroundColor Cyan
    Invoke-RestMethod -Uri "https://astral.sh/uv/install.ps1" | Invoke-Expression
    Add-PathEntry (Join-Path $env:USERPROFILE ".local\bin")
    Add-PathEntry (Join-Path $env:USERPROFILE ".cargo\bin")
    if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
        throw "uv was installed but is not yet available in PATH. Restart PowerShell and retry."
    }
}

# 2. Resolve wheel asset from GitHub Releases (fallback to git+https).
$InstallSource = ""
$ApiUrl = if ($Version) { "$ApiBase/tags/$Version" } else { "$ApiBase/latest" }
try {
    $Headers = @{ "User-Agent" = "quill-installer" }
    $Release = Invoke-RestMethod -Uri $ApiUrl -Headers $Headers -TimeoutSec 15
    $WheelAsset = $Release.assets | Where-Object { $_.name -like "*.whl" } | Select-Object -First 1
    if ($WheelAsset -and $WheelAsset.browser_download_url) {
        $InstallSource = [string]$WheelAsset.browser_download_url
    }
}
catch {
    Write-Warning "Could not resolve wheel asset from GitHub Releases ($($_.Exception.Message)). Falling back to Git repository."
}

if (-not $InstallSource) {
    $InstallSource = if ($Version) { "git+$GitUrl@$Version" } else { "git+$GitUrl" }
}

# 3. Install quill (exposes both 'quill' and 'git-quill').
Write-Host "Installing quill from: $InstallSource" -ForegroundColor Cyan
& uv tool install --force --upgrade $InstallSource
if ($LASTEXITCODE -ne 0) {
    throw "Failed to install quill via 'uv tool install' (exit code $LASTEXITCODE)."
}

& uv tool update-shell | Out-Null
$BinDir = (& uv tool dir --bin).Trim()
Add-PathEntry $BinDir

# 4. Verify installation.
$InstalledVersion = & quill --version
Write-Host "Installed successfully: $InstalledVersion" -ForegroundColor Green
Write-Host ""
Write-Host "Next steps:" -ForegroundColor Yellow
Write-Host "  1. quill config        # Configure your OpenRouter API key and default model"
Write-Host "  2. quill --help        # Explore available commands and flags"
Write-Host "  3. git quill --check   # Preview changes safely without modifying Git"
