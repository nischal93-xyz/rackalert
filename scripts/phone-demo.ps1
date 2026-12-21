# Start RackAlert and print a free public HTTPS link you can open on your phone (Windows).
# Requires Docker Desktop and Python 3. No accounts needed.
#   powershell -ExecutionPolicy Bypass -File scripts\phone-demo.ps1
$ErrorActionPreference = "Stop"
Set-Location (Join-Path $PSScriptRoot "..")

if (-not (Test-Path ".env")) {
  python -m pip install --quiet --user cryptography
  python scripts/bootstrap_dev.py
}

Write-Host "Building and starting RackAlert (first run takes a few minutes)..."
docker compose --profile tunnel up -d --build

Write-Host "Waiting for the public HTTPS link..."
$url = $null
for ($i = 0; $i -lt 90 -and -not $url; $i++) {
  $logs = docker compose --profile tunnel logs tunnel 2>$null | Out-String
  $m = [regex]::Matches($logs, "https://[a-z0-9-]+\.trycloudflare\.com")
  if ($m.Count -gt 0) { $url = $m[$m.Count - 1].Value } else { Start-Sleep -Seconds 2 }
}
if (-not $url) { Write-Error "No tunnel URL yet. Check: docker compose --profile tunnel logs tunnel" }

Write-Host ""
Write-Host "  RackAlert is live:  $url" -ForegroundColor Green
Write-Host ""
Write-Host "  On your phone: open the link, create an account, set up 2FA,"
Write-Host "  (iPhone: Share > Add to Home Screen, open from the home screen),"
Write-Host "  then On-call > Enable phone push > Send test alert."
Write-Host "  Stop with: docker compose --profile tunnel down"
Start-Process $url
