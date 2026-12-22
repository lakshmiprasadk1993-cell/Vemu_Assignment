$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

$cf = (Get-Command cloudflared -ErrorAction SilentlyContinue).Source
if (-not $cf) {
    $cf = @("C:\Program Files (x86)\cloudflared\cloudflared.exe", "C:\Program Files\cloudflared\cloudflared.exe") |
        Where-Object { Test-Path $_ } | Select-Object -First 1
}
if (-not $cf) {
    Write-Error "cloudflared.exe not found. Install via: winget install Cloudflare.cloudflared"
}

Write-Host "Starting public HTTPS tunnel to http://127.0.0.1:5000 ..." -ForegroundColor Cyan
Write-Host "Make sure start_offline.ps1 (app.py) is running in another window." -ForegroundColor Yellow
& $cf tunnel --url http://127.0.0.1:5000 --protocol http2 --no-autoupdate
