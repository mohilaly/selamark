# Make Setup.exe from the built app folder with Inno Setup (build_win.ps1 calls this). A failed
# ISCC fails the build, and an installer left from an earlier build is removed first, so it is
# never reported as this one. Without Inno Setup installed, the app folder is zipped instead.
param(
    [Parameter(Mandatory)][string]$Version,
    [Parameter(Mandatory)][string]$SourceDir,
    [Parameter(Mandatory)][string]$OutDir,
    [string]$Iscc
)
$ErrorActionPreference = 'Stop'
if (-not $Iscc) {      # Inno Setup 6 or later, installed for the user or for everyone
    $Iscc = @("$env:LOCALAPPDATA\Programs", ${env:ProgramFiles(x86)}, $env:ProgramFiles) | Where-Object { $_ } |
        ForEach-Object { Get-ChildItem -Path $_ -Filter 'Inno Setup *' -Directory -ErrorAction SilentlyContinue } |
        Sort-Object Name -Descending | ForEach-Object { Join-Path $_.FullName 'ISCC.exe' } |
        Where-Object { Test-Path $_ } | Select-Object -First 1
}
if (-not $Iscc) {
    $zip = Join-Path $OutDir "selamark-$Version-win64.zip"
    Compress-Archive -Force $SourceDir $zip
    Get-Item -LiteralPath $zip
    return
}
$setup = Join-Path $OutDir "selamark-$Version-win64-setup.exe"
if (Test-Path -LiteralPath $setup) { Remove-Item -LiteralPath $setup -Force }
& $Iscc /Q "/DAppVersion=$Version" "/DSourceDir=$SourceDir" "/DOutDir=$OutDir" (Join-Path $PSScriptRoot 'installer.iss')
if ($LASTEXITCODE -ne 0) { throw "Inno Setup failed (exit code $LASTEXITCODE): no installer was made" }
if (-not (Test-Path -LiteralPath $setup)) { throw "Inno Setup reported success but made no $setup" }
Get-Item -LiteralPath $setup
