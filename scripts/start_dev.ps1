# Standardized local development startup for Healthcare-dispute-platform
# Standard ports:
#   - OIDC Dev Server : http://127.0.0.1:8081
#   - FastAPI Backend : http://127.0.0.1:8000
#   - Pre-IDR Engine  : http://localhost:5174
#   - Payer CRM       : http://localhost:5175

$ErrorActionPreference = 'Stop'
$RootDir = Split-Path -Parent $PSScriptRoot
$PythonExe = Join-Path $RootDir '.venv\Scripts\python.exe'

function Test-PortListening([int]$Port) {
    return [bool](Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue)
}

function Wait-HttpReady([string]$Url, [string]$Label, [int]$TimeoutSeconds = 30) {
    $deadline = (Get-Date).AddSeconds($TimeoutSeconds)
    while ((Get-Date) -lt $deadline) {
        try {
            $resp = Invoke-WebRequest -Uri $Url -UseBasicParsing -TimeoutSec 2
            if ($resp.StatusCode -lt 500) {
                Write-Host "$Label is ready ($Url)"
                return
            }
        } catch {}
        Start-Sleep -Milliseconds 500
    }
    throw "Timed out waiting for $Label at $Url"
}

if (-not (Test-PortListening 8081)) {
    Start-Process -FilePath $PythonExe -ArgumentList 'scripts/dev_oidc_server.py', 'serve' -WorkingDirectory $RootDir
    Write-Host 'Started OIDC Dev Server on http://127.0.0.1:8081'
} else {
    Write-Host 'OIDC Dev Server already listening on port 8081'
}
Wait-HttpReady 'http://127.0.0.1:8081/health' 'OIDC Dev Server'

if (-not (Test-PortListening 8000)) {
    $env:APP_ENV = 'development'
    Start-Process -FilePath $PythonExe -ArgumentList '-m', 'uvicorn', 'backend.app.main:app', '--host', '127.0.0.1', '--port', '8000' -WorkingDirectory $RootDir
    Write-Host 'Started FastAPI Backend on http://127.0.0.1:8000'
} else {
    Write-Host 'FastAPI Backend already listening on port 8000'
}
Wait-HttpReady 'http://127.0.0.1:8000/health' 'FastAPI Backend'

if (-not (Test-PortListening 5174)) {
    Start-Process -FilePath 'npm.cmd' -ArgumentList 'run', 'dev' -WorkingDirectory (Join-Path $RootDir 'apps\preidr-engine')
    Write-Host 'Started Pre-IDR Engine on http://localhost:5174'
} else {
    Write-Host 'Pre-IDR Engine already listening on port 5174'
}

if (-not (Test-PortListening 5175)) {
    Start-Process -FilePath 'npm.cmd' -ArgumentList 'run', 'dev' -WorkingDirectory (Join-Path $RootDir 'apps\payer-crm')
    Write-Host 'Started Payer CRM on http://localhost:5175'
} else {
    Write-Host 'Payer CRM already listening on port 5175'
}
