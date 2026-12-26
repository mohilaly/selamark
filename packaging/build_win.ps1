# Build the Windows app folder and Setup.exe.  Run from the repo root:  pwsh packaging\build_win.ps1
$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
Set-Location $root
$ver = (uv run python -c 'import sela_mark; print(sela_mark.__version__)').Trim()   # the one version: sela_mark/__init__.py
if ($LASTEXITCODE -or -not $ver) { throw 'could not read the version from sela_mark' }
# Every build: the bundled ffmpeg and ffprobe are used only if they are the pinned build (built on Linux
# from the pinned sources: the ffmpeg-windows artifact of a CI run, or packaging/fetch_ffmpeg.py there).
uv run python packaging\fetch_ffmpeg.py
if ($LASTEXITCODE) { throw 'packaging\ffmpeg\windows does not hold the pinned ffmpeg build' }
uv run python packaging\make_icons.py
if ($LASTEXITCODE) { throw 'making the icons failed' }
$v = ($ver.Split('.') + @('0','0','0'))[0..3] -join ', '
@"
VSVersionInfo(ffi=FixedFileInfo(filevers=($v), prodvers=($v)),
  kids=[StringFileInfo([StringTable('040904B0', [StringStruct('CompanyName', 'Mo Hilaly'),
  StringStruct('FileDescription', 'Underprint forensic watermark'), StringStruct('FileVersion', '$ver'),
  StringStruct('ProductName', 'Underprint'), StringStruct('ProductVersion', '$ver')])]),
  VarFileInfo([VarStruct('Translation', [1033, 1200])])])
"@ | Set-Content packaging\build-assets\version_info.txt -Encoding utf8
uv run pyinstaller --noconfirm --clean --log-level WARN --distpath dist --workpath build packaging\selamark.spec
if ($LASTEXITCODE) { throw 'pyinstaller failed' }
$iscc = if ($env:SELAMARK_ISCC) { @{ Iscc = $env:SELAMARK_ISCC } } else { @{} }   # the release pins its Inno Setup
& packaging\make_installer.ps1 -Version $ver -SourceDir "$root\dist\selamark" -OutDir "$root\dist" @iscc
