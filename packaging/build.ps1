<#
  One-step build: unit tests -> self-test -> package -> verify output

  Usage (run from the project root):
    powershell -ExecutionPolicy Bypass -File packaging\build.ps1
    powershell -ExecutionPolicy Bypass -File packaging\build.ps1 -SkipTests
    powershell -ExecutionPolicy Bypass -File packaging\build.ps1 -SkipTests -SkipSelftest   # package only
    powershell -ExecutionPolicy Bypass -File packaging\build.ps1 -VerifyOnly                # verify dist/ only

  Exit code: 0 success; non-zero means a step failed (the failing line is shown in red).
#>
[CmdletBinding()]
param(
  [string]$Python = "",   # interpreter to use; if empty, prefer the DSH-bundled Python with bleak, then python on PATH
  [switch]$SkipTests,
  [switch]$SkipSelftest,
  [switch]$NoClean,
  [switch]$VerifyOnly
)

$ErrorActionPreference = "Stop"

# Use UTF-8 everywhere: this script, child python processes and redirected output share one encoding (mixed GBK/UTF-8 gets garbled)
try {
  $null = & chcp 65001
  [Console]::OutputEncoding = [System.Text.UTF8Encoding]::new()
  $OutputEncoding = [System.Text.UTF8Encoding]::new()
} catch { }
$env:PYTHONIOENCODING = "utf-8"
$env:PYTHONUTF8 = "1"
$ProgressPreference = "SilentlyContinue"

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$Root = Split-Path -Parent $ScriptDir
Set-Location $Root

function Say([string]$msg) { Write-Host $msg -ForegroundColor Cyan }
function Ok([string]$msg)  { Write-Host "  [OK]   $msg" -ForegroundColor Green }
function Die([string]$msg) { Write-Host "  [FAIL] $msg" -ForegroundColor Red; exit 1 }

$Bundled = "C:\Users\Administrator\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe"

# ---------- 0. Pick the interpreter (prefer one with bleak, or the exe finds no devices) ----------
if (-not $Python) {
  if (Test-Path $Bundled) { $Python = $Bundled }
  else {
    $cmd = Get-Command python -ErrorAction SilentlyContinue
    if ($cmd) { $Python = $cmd.Source } else { Die "Python not found: pass -Python <path>" }
  }
}
if (-not (Test-Path $Python)) {
  $cmd = Get-Command $Python -ErrorAction SilentlyContinue
  if (-not $cmd) { Die "Interpreter not found: $Python" }
  $Python = $cmd.Source
}
Say "Interpreter: $Python"
$ver = & $Python -c "import sys; print(sys.version.split()[0])"
Ok "Python $ver"

# ---------- 1. Dependency check ----------
if (-not $VerifyOnly) {
  & $Python -c "import bleak" 2>$null
  if ($LASTEXITCODE -ne 0) {
    Die "This interpreter has no bleak, so the exe would find no BLE devices. Pass -Python with an interpreter that has bleak (e.g. $Bundled)"
  }
  $bleakVer = & $Python -c "import importlib.metadata as m; print(m.version('bleak'))"
  Ok "bleak $bleakVer"

  & $Python -c "import PyInstaller" 2>$null
  if ($LASTEXITCODE -ne 0) {
    Say "Installing PyInstaller ..."
    & $Python -m pip install --quiet pyinstaller
    if ($LASTEXITCODE -ne 0) {
      Say "Retrying once (occasional network SSL failure) ..."
      & $Python -m pip install --quiet pyinstaller
    }
    & $Python -c "import PyInstaller" 2>$null
    if ($LASTEXITCODE -ne 0) { Die "PyInstaller installation failed" }
  }
  $pi = & $Python -c "import PyInstaller; print(PyInstaller.__version__)"
  Ok "PyInstaller $pi"
}

# ---------- 2. Unit tests ----------
if (-not $VerifyOnly -and -not $SkipTests) {
  Say "Running unit tests ..."
  & $Python -m unittest discover -s winapp -p "test_*.py"
  if ($LASTEXITCODE -ne 0) { Die "Unit tests failed; packaging aborted" }
  Ok "Unit tests passed"
}

# ---------- 3. Self-test ----------
if (-not $VerifyOnly -and -not $SkipSelftest) {
  Say "Running --selftest (simulated device, end to end) ..."
  & $Python winapp\atk_hp20.py --selftest | Select-Object -Last 2
  if ($LASTEXITCODE -ne 0) { Die "--selftest failed; packaging aborted" }
  Ok "Self-test passed"
}

# ---------- 4. Package ----------
if (-not $VerifyOnly) {
  if (-not $NoClean) {
    Say "Cleaning build/ and dist/ ..."
    if (Test-Path build) { Remove-Item build -Recurse -Force }
    if (Test-Path dist)  { Remove-Item dist  -Recurse -Force }
    Ok "Cleaned"
  }
  Say "Packaging with PyInstaller (spec: packaging\hp20.spec) ..."
  $sw = [Diagnostics.Stopwatch]::StartNew()
  & $Python -m PyInstaller --noconfirm packaging\hp20.spec
  $sw.Stop()
  if ($LASTEXITCODE -ne 0) { Die "PyInstaller packaging failed" }
  Ok ("Packaging done in {0:N1}s" -f $sw.Elapsed.TotalSeconds)
}

# Include the user guide (the build empties dist, so copy it in every time)
$readme = Join-Path $ScriptDir "使用说明.txt"
if (Test-Path $readme) {
  Copy-Item $readme (Join-Path $Root "dist") -Force
  Ok "Copied the user guide to dist\使用说明.txt"
}

# ---------- 5. Verify output ----------
Say "Verifying output ..."
& $Python packaging\verify_dist.py
if ($LASTEXITCODE -ne 0) { Die "Output verification failed (see the output above)" }

Say ""
Say "All done. Output is in dist\:"
Get-ChildItem dist -File | ForEach-Object {  if ($_.Length -ge 1MB) { Ok ("{0}  {1:N2} MB" -f $_.Name, ($_.Length / 1MB)) }  else { Ok ("{0}  {1:N1} KB" -f $_.Name, ($_.Length / 1KB)) }}
Say ""
Say "Everyday use: double-click dist\HP20-Controller.exe; troubleshooting: dist\hp20-cli.exe --probe <address>"
exit 0