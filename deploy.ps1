param(
    [ValidateSet("deploy", "status", "update", "scale", "destroy")]
    [string]$Command = "deploy",
    [int]$Workers = 2
)

$ErrorActionPreference = "Stop"
$vpn = Get-NetAdapter | Where-Object { $_.Status -eq "Up" -and $_.InterfaceDescription -match "TAP|OpenVPN|Wintun" }
if (-not $vpn) {
    Write-Host "OpenVPN adapter is not up. Connect the student VPN profile in Windows OpenVPN, then rerun."
    exit 1
}

$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$wslRoot = (wsl wslpath -a "$root").Trim()
$env:WORKERS = "$Workers"
wsl -e bash -lc "cd '$wslRoot' && WORKERS=$Workers ./deploy.sh $Command"
