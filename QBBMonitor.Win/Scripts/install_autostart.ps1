param(
    [string]$ExePath = "",
    [switch]$Uninstall
)

$ErrorActionPreference = "Stop"
$runKey = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Run"
$name = "QBBMonitor"

if ($Uninstall) {
    if (Test-Path $runKey) {
        Remove-ItemProperty -Path $runKey -Name $name -ErrorAction SilentlyContinue
    }
    Write-Host "QBBMonitor login autostart removed."
    exit 0
}

if ([string]::IsNullOrWhiteSpace($ExePath)) {
    $ExePath = Join-Path $PSScriptRoot "..\..\dist\QBBMonitor.Win\QBBMonitor.exe"
}
$ExePath = (Resolve-Path $ExePath).Path
if (-not (Test-Path $ExePath)) {
    throw "Tray executable not found: $ExePath"
}

New-Item -Path $runKey -Force | Out-Null
Set-ItemProperty -Path $runKey -Name $name -Value ('"' + $ExePath + '"')
Write-Host "Login autostart installed: $ExePath"
