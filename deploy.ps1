param(
    [ValidateSet("setup", "check", "deploy", "status", "update", "scale", "destroy")]
    [string]$Command = "deploy",
    [ValidateRange(0, 100)]
    [int]$Workers = 2,
    [string]$Distribution = "Ubuntu",
    [string]$CloudProjectEnv,
    [string]$SshKeyPath,
    [string]$JumpHost,
    [string]$JumpUser
)

$ErrorActionPreference = "Stop"
$vpn = Get-NetAdapter | Where-Object { $_.Status -eq "Up" -and $_.InterfaceDescription -match "TAP|OpenVPN|Wintun" }
if (-not $vpn) {
    Write-Host "OpenVPN adapter not detected. The script will check Keystone connectivity."
}
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$arguments = @("--distribution", $Distribution, "--cd", $root, "--exec", "env", "WORKERS=$Workers")
if (-not $CloudProjectEnv) { $CloudProjectEnv = $env:CLOUD_PROJECT_ENV }
if (-not $SshKeyPath) { $SshKeyPath = $env:SSH_KEY_PATH }
if (-not $JumpHost) { $JumpHost = $env:SSH_JUMP_HOST }
if (-not $JumpUser) { $JumpUser = $env:SSH_JUMP_USER }
if ($CloudProjectEnv) { $arguments += "CLOUD_PROJECT_ENV=$CloudProjectEnv" }
if ($SshKeyPath) { $arguments += "SSH_KEY_PATH=$SshKeyPath" }
if ($JumpHost) { $arguments += "SSH_JUMP_HOST=$JumpHost" }
if ($JumpUser) { $arguments += "SSH_JUMP_USER=$JumpUser" }
if ($env:WEATHER_ENDPOINT) { $arguments += "WEATHER_ENDPOINT=$env:WEATHER_ENDPOINT" }
if ($env:CONTROL_FLAVOR) { $arguments += "CONTROL_FLAVOR=$env:CONTROL_FLAVOR" }
if ($env:WORKER_FLAVOR) { $arguments += "WORKER_FLAVOR=$env:WORKER_FLAVOR" }
if ($env:NAME_PREFIX) { $arguments += "NAME_PREFIX=$env:NAME_PREFIX" }
$arguments += @("bash", "./deploy.sh", $Command)
& wsl.exe @arguments
exit $LASTEXITCODE
