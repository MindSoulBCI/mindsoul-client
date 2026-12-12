param([ValidateSet('Check','Setup','Hardware','Simulator','Replay','Build')][string]$Action='Check')
$ErrorActionPreference='Stop'
$env:MINDSOUL_BACKEND_URL='https://mindsoul.cn'
$env:PYTHONUTF8='1'
$env:PYTHONIOENCODING='utf-8'
Set-Location (Split-Path -Parent $PSScriptRoot)
$root=(Get-Location).Path
$appVersion=(Get-Content (Join-Path $root "package.json") -Raw | ConvertFrom-Json).version
New-Item -ItemType Directory -Force -Path "$root\handoff-logs" | Out-Null
Start-Transcript -Path "$root\handoff-logs\$Action-$(Get-Date -Format yyyyMMdd-HHmmss).txt" | Out-Null
function Run([string]$exe,[string[]]$arguments) {
    & $exe @arguments
    if ($LASTEXITCODE -ne 0) { throw "$exe failed (exit $LASTEXITCODE). See the transcript." }
}
function Require([string]$name) {
    if (-not (Get-Command $name -ErrorAction SilentlyContinue)) { throw "Missing $name. Read START-HERE.txt and restart this terminal after installation." }
}
function PythonCheck([string]$exe,[string[]]$prefix=@()) {
    Run $exe ($prefix + @((Join-Path $PSScriptRoot 'check-python.py')))
}
try {
    if (-not [Environment]::Is64BitOperatingSystem -or $env:OS -ne 'Windows_NT') { throw 'Windows 10/11 x64 required.' }
    $env:Path="$env:USERPROFILE\.cargo\bin;$env:Path"
    $py="$root\.venv\Scripts\python.exe"
    Require 'node'; Require 'npm.cmd'; Require 'cargo'
    Run 'node' @((Join-Path $PSScriptRoot 'check-node.cjs'))
    Run 'cargo' @('--version')
    if ($Action -eq 'Setup') {
        if (-not (Test-Path $py)) {
            Require 'py'; PythonCheck 'py' @('-3.10')
            Run 'py' @('-3.10','-m','venv','.venv')
        }
        PythonCheck $py
        Run $py @('-m','pip','install','--upgrade','pip')
        Run $py @('-m','pip','install','torch>=2.6,<3','--index-url','https://download.pytorch.org/whl/cpu')
        Run $py @('-m','pip','install','-e','.\bci-py','pyinstaller','pytest')
        Run 'npm.cmd' @('ci')
        & cargo tauri --version
        if ($LASTEXITCODE -ne 0) { Run 'cargo' @('install','tauri-cli','--version','^2','--locked') }
        New-Item -ItemType Directory -Force -Path '.\src-tauri\resources\sidecars\bci-py' | Out-Null
        Set-Content '.\src-tauri\resources\sidecars\bci-py\SOURCE-MODE.txt' 'Development mode uses project .venv; Build replaces this folder with the frozen sidecar.'
    }
    if (-not (Test-Path $py)) { throw 'Run 02-setup.cmd first.' }
    PythonCheck $py
    Run $py @((Join-Path $PSScriptRoot 'check-release-locks.py'))
    if ($Action -ne 'Replay' -and $Action -ne 'Setup') { Run $py @('.\handoff\check-sdk.py') }
    else { Run $py @((Join-Path $PSScriptRoot 'check-replay.py')) }
    if ($Action -eq 'Check') {
        Write-Host 'SDK import passed. This is NOT a hardware connection test.'
        Write-Host 'Rust linker, WebView2, account and physical device must still be checked.'
    } elseif ($Action -eq 'Hardware' -or $Action -eq 'Simulator' -or $Action -eq 'Replay') {
        if (-not (Test-Path '.\node_modules')) { throw 'Run 02-setup.cmd first.' }
        if ($Action -eq 'Hardware') { $env:BCI_SDK_MODE='hardware'; Write-Host 'REAL SDK MODE: use a compatible physical device.' }
        elseif ($Action -eq 'Replay') { $env:BCI_SDK_MODE='replay'; Write-Host 'OFFLINE REPLAY TEST: virtual device, no hardware SDK preflight.' }
        else { $env:BCI_SDK_MODE='simulator'; Write-Host 'SIMULATED DATA ONLY: not valid for hardware acceptance.' }
        Run 'cargo' @('tauri','dev')
    } elseif ($Action -eq 'Build') {
        $env:BCI_SDK_MODE='hardware'
        Run $py @('-m','pytest','-q','.\bci-py\tests')
        Run 'npm.cmd' @('test','--','--run')
        Run 'npm.cmd' @('run','test:collection')
        Push-Location '.\bci-py'
        try { Run $py @('-m','PyInstaller','bci-py.spec','--clean','--noconfirm') } finally { Pop-Location }
        $sidecar='.\src-tauri\resources\sidecars\bci-py'
        if (Test-Path $sidecar) { Remove-Item $sidecar -Recurse -Force }
        Copy-Item '.\bci-py\dist\bci-py' $sidecar -Recurse
        Run 'cargo' @('tauri','build','--no-bundle')
        $portable="$root\portable-output"
        if (Test-Path $portable) { throw 'portable-output already exists. Rename or remove it before rebuilding.' }
        New-Item -ItemType Directory -Path "$portable\resources\sidecars" -Force | Out-Null
        Copy-Item '.\src-tauri\target\release\mindsoul.exe' "$portable\mindsoul.exe"
        Copy-Item $sidecar "$portable\resources\sidecars\bci-py" -Recurse
        Copy-Item '.\18-diagnose-huiren-usb.cmd' "$portable\18-diagnose-huiren-usb.cmd"
        Copy-Item '.\handoff\portable-start.cmd' "$portable\START-HARDWARE.cmd"
        Copy-Item '.\handoff\portable-start-replay.cmd' "$portable\START-REPLAY.cmd"
        Copy-Item '.\handoff\portable-readme.md' "$portable\README.md"
        foreach ($doc in @('USER-GUIDE.md','RELEASE-NOTES.md','THIRD-PARTY-NOTICES.md','BORUIEN-CONNECTION.md','MI-V26.md','ROBOT-PARADIGMS.md','DEPLOYMENT.md')) {
            Copy-Item (Join-Path $root $doc) (Join-Path $portable $doc)
        }
        Copy-Item '.\handoff\portable-start-here.txt' "$portable\START-HERE.txt"
        Copy-Item '.\19-check-online-token.cmd' "$portable\19-check-online-token.cmd"
        New-Item -ItemType Directory -Force -Path "$portable\handoff" | Out-Null
        Copy-Item '.\handoff\check-online-token.ps1' "$portable\handoff\check-online-token.ps1"
        Copy-Item ".\protocols-20261124" "$portable\protocols-20261124" -Recurse
        New-Item -ItemType Directory -Path "$portable/OpenLAV/emotion" -Force | Out-Null
        Copy-Item './public/bci-web/affect-materials/ATTRIBUTION.md' "$portable/OpenLAV/ATTRIBUTION.md"
        Copy-Item './public/bci-web/affect-materials/emotion/stimulus_manifest.csv' "$portable/OpenLAV/emotion/stimulus_manifest.csv"
        Copy-Item '.\docs\IMAGE32-API.md' "$portable\IMAGE32-API.md"
        Copy-Item '.\20-configure-image32.cmd' "$portable\20-configure-image32.cmd"
        Copy-Item '.\handoff\configure-image32.ps1' "$portable\handoff\configure-image32.ps1"
        Set-Content "$portable\VERSION.txt" "Mindsoul $appVersion - formal BrainToken settlement"
        Compress-Archive -Path "$portable\*" -DestinationPath "$root\Mindsoul${appVersion}-Windows-Portable.zip" -Force
        Write-Host 'Portable zip built. Test it on a second Windows PC before delivery.'
    }
} catch { Write-Host "FAILED: $_" -ForegroundColor Red; exit 1 }
finally { Stop-Transcript | Out-Null }
