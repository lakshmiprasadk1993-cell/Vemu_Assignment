$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

if (-not (Test-Path ".\smart_assignment.db")) {
    Write-Host "Initializing and seeding database..."
    .\.venv\Scripts\python.exe .\seed.py
}

Write-Host ""
Write-Host "==========================================================" -ForegroundColor Cyan
Write-Host " Smart Assignment Submission System (Offline Web & Mobile)" -ForegroundColor Cyan
Write-Host "==========================================================" -ForegroundColor Cyan
Write-Host " Local Web URL   : http://127.0.0.1:5000"
Write-Host " Local Mobile App: http://127.0.0.1:5000/mobile"

$ips = (Get-NetIPAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue |
    Where-Object { $_.IPAddress -notlike "127.*" -and $_.IPAddress -notlike "169.254.*" }).IPAddress
foreach ($ip in $ips) {
    Write-Host " Offline LAN Web : http://$ip`:5000"
    Write-Host " Offline LAN App : http://$ip`:5000/mobile"
}
Write-Host "==========================================================" -ForegroundColor Cyan
Write-Host "Press Ctrl+C to stop the server."
Write-Host ""

.\.venv\Scripts\python.exe .\app.py
