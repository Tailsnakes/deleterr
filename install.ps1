# Deleterr installer for Windows (non-Docker).
#
# Creates a virtual environment in .venv, installs Deleterr into it from
# this folder, and scaffolds config\settings.yaml from the example if one
# does not exist yet. Safe to re-run: an existing venv is reused and an
# existing settings.yaml is never overwritten.
#
# When uv is on PATH, the install is lockfile-pinned (uv sync --frozen,
# using uv.lock) so reinstalls reproduce the tested dependency versions;
# without uv it falls back to a plain venv + pip install.
#
# Usage (from this folder, in PowerShell):
#   .\install.ps1
#   .\install.ps1 -Python "py"        # use the Python launcher instead
#
# Requires Python 3.12 or newer on PATH (or the py launcher).

param(
    [string]$Python = "python"
)

$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

function Fail($message) {
    Write-Host ""
    Write-Host "ERROR: $message" -ForegroundColor Red
    exit 1
}

# --- Find Python -----------------------------------------------------------
$pythonExe = $null
$pythonArgs = @()
if (Get-Command $Python -ErrorAction SilentlyContinue) {
    $pythonExe = $Python
} elseif (Get-Command py -ErrorAction SilentlyContinue) {
    $pythonExe = "py"
    $pythonArgs = @("-3")
} else {
    Fail "Python was not found on PATH. Install Python 3.12+ from https://www.python.org/downloads/ (tick 'Add python.exe to PATH'), then re-run this script."
}

$version = & $pythonExe @pythonArgs -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}')"
if ($LASTEXITCODE -ne 0) { Fail "Could not run Python via '$Python'." }
$parts = $version.Split(".")
if ([int]$parts[0] -lt 3 -or ([int]$parts[0] -eq 3 -and [int]$parts[1] -lt 12)) {
    Fail "Deleterr requires Python 3.12 or newer; found Python $version."
}
Write-Host "Using Python $version ($pythonExe)"

# --- Install ---------------------------------------------------------------
$uvCmd = Get-Command uv -ErrorAction SilentlyContinue
$lockfile = Join-Path $PSScriptRoot "uv.lock"
if ($uvCmd -and (Test-Path $lockfile)) {
    # Preferred path: install the exact dependency versions pinned in
    # uv.lock. uv creates .venv itself; --no-dev keeps test-only
    # dependencies out of the install.
    Write-Host "Installing Deleterr with uv (uv sync --frozen, pinned by uv.lock) ..."
    & uv sync --frozen --no-dev
    if ($LASTEXITCODE -ne 0) { Fail "uv sync failed - see the output above. (Fix the problem, or remove uv from PATH to fall back to pip.)" }
} else {
    $venvPython = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
    if (Test-Path $venvPython) {
        Write-Host "Virtual environment already exists (.venv) - reusing it."
    } else {
        Write-Host "Creating virtual environment in .venv ..."
        & $pythonExe @pythonArgs -m venv .venv
        if ($LASTEXITCODE -ne 0) { Fail "Failed to create the virtual environment." }
    }

    Write-Host "Installing Deleterr (pip install .) ..."
    & $venvPython -m pip install --upgrade pip | Out-Null
    & $venvPython -m pip install .
    if ($LASTEXITCODE -ne 0) { Fail "pip install failed - see the output above." }
}

$deleterrExe = Join-Path $PSScriptRoot ".venv\Scripts\deleterr.exe"
if (-not (Test-Path $deleterrExe)) {
    Fail "Install finished but .venv\Scripts\deleterr.exe was not created."
}

# --- Scaffold config -------------------------------------------------------
$settings = Join-Path $PSScriptRoot "config\settings.yaml"
if (Test-Path $settings) {
    Write-Host "config\settings.yaml already exists - leaving it untouched."
} else {
    Copy-Item (Join-Path $PSScriptRoot "config\settings.yaml.example") $settings
    Write-Host "Created config\settings.yaml from the example - edit it and replace the YOUR_* placeholders."
}

# --- Next steps ------------------------------------------------------------
Write-Host ""
Write-Host "Done. Next steps:" -ForegroundColor Green
Write-Host "  1. Edit config\settings.yaml (Plex token, Sonarr/Radarr API keys)."
Write-Host "  2. Validate the setup (checks config + connectivity, deletes nothing):"
Write-Host "       .venv\Scripts\deleterr.exe --validate"
Write-Host "  3. Do a single dry-run (dry_run stays true in the config until you change it):"
Write-Host "       .venv\Scripts\deleterr.exe --run-once"
Write-Host "  4. Optional: register the daily scheduled task (03:30):"
Write-Host "       .\register-task.ps1"
Write-Host ""
Write-Host "No --config flag is needed when running from this folder: Deleterr"
Write-Host "finds config\settings.yaml automatically."
