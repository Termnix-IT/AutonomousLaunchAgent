$root = Split-Path -Parent $PSScriptRoot
$logDir = Join-Path $root "logs"
$logFile = Join-Path $logDir "health_check.log"

New-Item -ItemType Directory -Force -Path $logDir | Out-Null
$message = "{0} powershell health check ok" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss")
Add-Content -Path $logFile -Value $message
Write-Output "powershell health check ok"
