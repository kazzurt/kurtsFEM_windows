param([string]$Python = 'python')
$ErrorActionPreference = 'Stop'
$ProjectRoot = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $ProjectRoot
$TaskTemporary = Join-Path $PSScriptRoot 'temporary'
New-Item -ItemType Directory -Force -Path $TaskTemporary | Out-Null
$env:TEMP = $TaskTemporary
$env:TMP = $TaskTemporary
$ProjectPython = Join-Path $ProjectRoot '.venv-structural\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $ProjectPython)) {
    & $Python -m venv --without-pip (Join-Path $ProjectRoot '.venv-structural')
    if ($LASTEXITCODE -ne 0) { throw 'Isolated environment creation failed' }
}
& uv --cache-dir (Join-Path $PSScriptRoot 'uv-cache') pip sync --python $ProjectPython (Join-Path $PSScriptRoot 'requirements-lock.txt')
if ($LASTEXITCODE -ne 0) { throw 'Pinned dependency installation failed' }
& $ProjectPython -c "import gmsh, OCP, meshio, numpy, scipy, pyvista, PySide6; print('Structural dependencies verified')"
if ($LASTEXITCODE -ne 0) { throw 'Dependency import verification failed' }
