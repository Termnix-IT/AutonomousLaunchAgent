$root = Split-Path -Parent $PSCommandPath
$pidPath = Join-Path $root 'data\agent.pid'

if (-not (Test-Path $pidPath)) {
    Write-Output 'AutonomousLaunchAgent is not running.'
    exit 0
}

$rawPid = (Get-Content $pidPath -ErrorAction SilentlyContinue | Select-Object -First 1).Trim()
if (-not $rawPid) {
    Remove-Item $pidPath -Force -ErrorAction SilentlyContinue
    Write-Output 'AutonomousLaunchAgent PID file was empty and has been removed.'
    exit 0
}

$agentPid = 0
if (-not [int]::TryParse($rawPid, [ref]$agentPid)) {
    Remove-Item $pidPath -Force -ErrorAction SilentlyContinue
    Write-Output 'AutonomousLaunchAgent PID file was invalid and has been removed.'
    exit 0
}

$process = Get-Process -Id $agentPid -ErrorAction SilentlyContinue
if (-not $process) {
    Remove-Item $pidPath -Force -ErrorAction SilentlyContinue
    Write-Output "AutonomousLaunchAgent process $agentPid was not found. Stale PID file removed."
    exit 0
}

try {
    Stop-Process -Id $agentPid -Force -ErrorAction Stop
    Remove-Item $pidPath -Force -ErrorAction SilentlyContinue
    Write-Output "AutonomousLaunchAgent stopped. PID=$agentPid"
}
catch {
    Write-Error ("Failed to stop AutonomousLaunchAgent PID {0}: {1}" -f $agentPid, $_.Exception.Message)
    exit 1
}
