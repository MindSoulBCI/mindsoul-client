$ErrorActionPreference = 'Stop'
Set-Location (Split-Path -Parent $PSScriptRoot)
Write-Host 'T: SSH tunnel already running (default); V: trusted VPN and Image32 API key'
$choice = Read-Host 'Select T or V'
if (!$choice -or $choice -eq 'T') {
    $env:EEG_IMAGE32_BASE_URL = 'http://127.0.0.1:18021/image32'
    Remove-Item Env:EEG_IMAGE32_TRUSTED_VPN -ErrorAction SilentlyContinue
} elseif ($choice -eq 'V') {
    $env:EEG_IMAGE32_BASE_URL = 'http://182.150.59.12:8502/model-api/image32'
    $env:EEG_IMAGE32_TRUSTED_VPN = '1'
    if (!$env:EEG_IMAGE32_API_KEY) {
        $key = Read-Host 'Image32 API key (hidden)' -AsSecureString
        $env:EEG_IMAGE32_API_KEY = [System.Net.NetworkCredential]::new('', $key).Password
    }
    if (!$env:EEG_IMAGE32_API_KEY) { throw 'Image32 API key is required in VPN mode.' }
} else { throw 'Choose T for SSH tunnel or V for trusted VPN.' }
$launcher = if (Test-Path -LiteralPath '.\mindsoul.exe') { '.\START-HARDWARE.cmd' } else { '.\03-start-hardware.cmd' }
try { & $launcher } finally { Remove-Item Env:EEG_IMAGE32_API_KEY -ErrorAction SilentlyContinue }
