<#
.SYNOPSIS
  Safely stops PostgreSQL without deleting persistent volumes.
#>
$RepoRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $RepoRoot
docker compose stop
Write-Host "CommercePilot containers stopped safely (persistent volumes preserved)." -ForegroundColor Green
