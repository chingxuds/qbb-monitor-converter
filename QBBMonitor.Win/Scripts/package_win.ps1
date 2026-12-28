param(
    [switch]$InstallAutostart,
    [switch]$SkipPyInstaller
)

$ErrorActionPreference = "Stop"
$winDir = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$root = (Resolve-Path (Join-Path $winDir "..")).Path
$dist = Join-Path $winDir "dist\QBBMonitor.Win"
$core = Join-Path $dist "core"

Write-Host "==> Generating tray icon"
python (Join-Path $PSScriptRoot "make_icon.py")
if ($LASTEXITCODE -ne 0) { throw "make_icon.py failed" }

Write-Host "==> Publishing WPF tray app (net8.0-windows, win-x64)"
dotnet publish (Join-Path $winDir "QBBMonitor.Win.csproj") `
    -c Release -r win-x64 --self-contained false `
    -p:PublishSingleFile=true -p:IncludeNativeLibrariesForSelfExtract=true `
    -o $dist
if ($LASTEXITCODE -ne 0) { throw "dotnet publish failed" }

Write-Host "==> Staging Python core into $core"
New-Item -ItemType Directory -Force -Path $core, (Join-Path $core "bin"), (Join-Path $core "work"), (Join-Path $core "logs") | Out-Null
$coreFiles = @(
    "qbb_pipeline.py", "qbb_config.py", "qbb_platform.py", "qbb_platform_win.py",
    "qbb_platform_mac.py", "qbb_listener.py", "qbb_watcher.py", "qbb_app_bridge.py",
    "config.windows.toml"
)
foreach ($f in $coreFiles) {
    Copy-Item (Join-Path $root $f) -Destination $core -Force
}
Copy-Item (Join-Path $core "config.windows.toml") -Destination (Join-Path $core "config.toml") -Force

$ffmpeg = Get-Command ffmpeg -ErrorAction SilentlyContinue
if ($ffmpeg) {
    Copy-Item $ffmpeg.Source -Destination (Join-Path $core "bin\ffmpeg.exe") -Force
    Write-Host "==> Bundled ffmpeg: $($ffmpeg.Source)"
} else {
    Write-Warning "ffmpeg not on PATH; please copy ffmpeg.exe into $core\bin\"
}

if (-not $SkipPyInstaller) {
    $pyi = Get-Command pyinstaller -ErrorAction SilentlyContinue
    if ($pyi) {
        Write-Host "==> Freezing Python core with PyInstaller (--onedir)"
        Push-Location $core
        try {
            pyinstaller --onedir --noconfirm --clean --name QBBMonitorCore `
                --hidden-import qbb_platform_win `
                --add-data "config.toml;." `
                qbb_app_bridge.py qbb_listener.py
        } finally {
            Pop-Location
        }
    } else {
        Write-Warning "pyinstaller not installed; core requires Python 3.11+ on target machine."
    }
}

if ($InstallAutostart) {
    & (Join-Path $PSScriptRoot "install_autostart.ps1") -ExePath (Join-Path $dist "QBBMonitor.exe")
}

Write-Host "==> Done: $dist"
Write-Host "Edit core\config.toml to fill NAS password and Bark keys, then launch QBBMonitor.exe."
