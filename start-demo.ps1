<#
.SYNOPSIS
  Starts CommercePilot AI locally (Docker PostgreSQL 16 + FastAPI API + Outbox Worker + Next.js Dashboard)
  and opens http://localhost:3000/login once ready.
#>
$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $RepoRoot

Write-Host "==> 1/5 Ensuring .env exists..." -ForegroundColor Cyan
if (-not (Test-Path ".env")) {
    Copy-Item ".env.example" ".env"
}

Write-Host "==> 2/5 Checking Docker Desktop & starting PostgreSQL 16 (port 5433)..." -ForegroundColor Cyan
docker info *> $null
if ($LASTEXITCODE -ne 0) {
    Write-Host "    Starting Docker Desktop..." -ForegroundColor Yellow
    docker desktop start
    if ($LASTEXITCODE -ne 0) {
        throw "Docker Desktop failed to start. Please open Docker Desktop manually and re-run .\start-demo.ps1."
    }
}

docker compose up -d postgres
$pgReady = $false
for ($i = 0; $i -lt 30; $i++) {
    docker exec commercepilot-postgres pg_isready -U commercepilot_admin -d commercepilot *> $null
    if ($LASTEXITCODE -eq 0) { $pgReady = $true; break }
    Start-Sleep -Seconds 2
}
if (-not $pgReady) {
    throw "PostgreSQL did not become ready in time."
}

Write-Host "==> 3/5 Running database migrations & idempotent international demo seed..." -ForegroundColor Cyan
$env:DATABASE_ADMIN_URL = "postgresql+psycopg://commercepilot_admin:commercepilot_admin_dev@localhost:5433/commercepilot"
$env:DATABASE_URL = "postgresql+psycopg://commercepilot_app:commercepilot_app_dev@localhost:5433/commercepilot"
Push-Location "$RepoRoot\apps\api"
try {
    .\.venv\Scripts\alembic.exe upgrade head
    .\.venv\Scripts\python.exe -m app.scripts.seed
} finally {
    Pop-Location
}

Write-Host "==> 4/5 Starting FastAPI API (port 8001), Background Worker, and Next.js Web (port 3000)..." -ForegroundColor Cyan

# Start API if port 8001 is not already serving CommercePilot /health
$apiRunning = $false
try {
    $h = Invoke-RestMethod -Uri "http://localhost:8001/health" -TimeoutSec 2
    if ($h.app -eq "CommercePilot AI") { $apiRunning = $true }
} catch {}

if (-not $apiRunning) {
    Start-Process powershell -ArgumentList @(
        "-NoExit",
        "-Command",
        "Set-Location '$RepoRoot\apps\api'; `$env:DATABASE_URL='$env:DATABASE_URL'; `$env:DATABASE_ADMIN_URL='$env:DATABASE_ADMIN_URL'; .\.venv\Scripts\uvicorn.exe app.main:app --host 0.0.0.0 --port 8001"
    )
}

# Start Worker
Start-Process powershell -ArgumentList @(
    "-NoExit",
    "-Command",
    "Set-Location '$RepoRoot\apps\api'; `$env:DATABASE_URL='$env:DATABASE_URL'; `$env:DATABASE_ADMIN_URL='$env:DATABASE_ADMIN_URL'; .\.venv\Scripts\python.exe -m app.modules.worker.runner"
)

# Start Next.js Web if port 3000 is not listening
$webListening = Get-NetTCPConnection -LocalPort 3000 -State Listen -ErrorAction SilentlyContinue
if (-not $webListening) {
    Start-Process powershell -ArgumentList @(
        "-NoExit",
        "-Command",
        "Set-Location '$RepoRoot\apps\web'; `$env:NEXT_PUBLIC_API_URL='http://localhost:8001'; npm run dev"
    )
}

Write-Host "==> 5/5 Waiting for API & Web Dashboard to become ready..." -ForegroundColor Cyan
$apiOk = $false
for ($i = 0; $i -lt 30; $i++) {
    try {
        $r = Invoke-RestMethod -Uri "http://localhost:8001/ready" -TimeoutSec 2
        if ($r.status -eq "ready") { $apiOk = $true; break }
    } catch {}
    Start-Sleep -Seconds 1
}

$webOk = $false
for ($i = 0; $i -lt 45; $i++) {
    try {
        $resp = Invoke-WebRequest -Uri "http://localhost:3000/login" -UseBasicParsing -TimeoutSec 2
        if ($resp.StatusCode -eq 200) { $webOk = $true; break }
    } catch {}
    Start-Sleep -Seconds 1
}

Write-Host ""
Write-Host "============================================================" -ForegroundColor Green
Write-Host " CommercePilot AI is running!" -ForegroundColor Green
Write-Host " Dashboard: http://localhost:3000/login" -ForegroundColor White
Write-Host " API Docs:  http://localhost:8001/docs" -ForegroundColor White
Write-Host "============================================================" -ForegroundColor Green

$credsFile = "$RepoRoot\apps\api\.demo-credentials.json"
if (Test-Path $credsFile) {
    $creds = Get-Content $credsFile -Raw | ConvertFrom-Json
    Write-Host "`nDemo Accounts:" -ForegroundColor Cyan
    $creds.accounts | Format-Table email, password, role, store -AutoSize
}

if ($webOk) {
    Start-Process "http://localhost:3000/login"
} else {
    Write-Host "Web server is still compiling; open http://localhost:3000/login in a few seconds." -ForegroundColor Yellow
}
