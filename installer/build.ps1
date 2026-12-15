# Run in PowerShell with the project's Python environment active.
param([string]$Python = "python", [switch]$WithQA)
$ErrorActionPreference = "Stop"
Push-Location (Split-Path -Parent $PSScriptRoot)
try {
    $version = & $Python -c "from app.update import APP_VERSION;print(APP_VERSION)"
    if ($LASTEXITCODE -or $version -notmatch '^\d+\.\d+\.\d+$') { throw "Expected a numeric AppProxy version" }
    $iscc = @(
        (Get-Command ISCC.exe -ErrorAction SilentlyContinue).Source
        "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe"
        ([IO.Path]::Combine([Environment]::GetFolderPath('ProgramFilesX86'), 'Inno Setup 6', 'ISCC.exe'))
    ) | Where-Object { $_ -and (Test-Path -LiteralPath $_) } | Select-Object -First 1
    if (!$iscc) { throw "Install Inno Setup 6 or add ISCC.exe to PATH" }
    & $Python -m PyInstaller --noconfirm --onefile --noconsole --name AppProxy --icon assets/app.ico @(
        "--add-data", "assets/app.ico;assets",
        "--add-data", "assets/config.default.json;.",
        "--add-data", "app/web;app/web",
        "--hidden-import", "webview.platforms.edgechromium",
        "--hidden-import", "pystray._win32",
        "--hidden-import", "socks",
        "--exclude-module", "tkinter",
        "--distpath", "dist", "--workpath", "build/installer", "entry.py"
    )
    if ($LASTEXITCODE) { throw "PyInstaller failed" }
    & $iscc /Q "/DAppVersion=$version" installer/AppProxy.iss
    if ($LASTEXITCODE) { throw "Inno Setup failed" }
    if ($WithQA) {
        & $iscc /Q /DQA "/DAppVersion=$version" installer/AppProxy.iss
        if ($LASTEXITCODE) { throw "QA package build failed" }
    }
    foreach ($name in @("AppProxy.exe","AppProxy-Setup-$version.exe")) {
        $hash = (Get-FileHash -LiteralPath "dist/$name").Hash.ToLowerInvariant()
        "$hash  $name" | Set-Content -Encoding ascii -LiteralPath "dist/$name.sha256"
        Write-Output "$name $hash"
    }
} finally {
    Pop-Location
}
