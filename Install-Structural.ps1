# Run in a dedicated PowerShell process. See WINDOWS-SETUP.md.
# -Standalone designates a NEW independent installation's primary PC and account.
[CmdletBinding()]
param([switch] $Standalone)
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
Set-Location -LiteralPath $PSScriptRoot
$policy = Join-Path $PSScriptRoot 'execution-policy.local.json'
if ($Standalone) {
    if ($env:KURTSFEM_EXECUTION_POLICY -or (Test-Path -LiteralPath $policy) -or
        (Test-Path -LiteralPath 'Remote FEA execution.md')) {
        throw 'A compute policy or operations guide already exists. Leave it intact. Read it before running without -Standalone.'
    }
} elseif (!$env:KURTSFEM_EXECUTION_POLICY -and !(Test-Path -LiteralPath $policy)) {
    throw 'No execution policy. For a new independent PC only, see WINDOWS-SETUP.md and use -Standalone.'
}
if (!(Get-Command uv -CommandType Application -ErrorAction SilentlyContinue)) {
    throw 'Install uv and reopen PowerShell. See WINDOWS-SETUP.md.'
}

$python = Join-Path $PSScriptRoot '.venv-structural\Scripts\python.exe'
if (!(Test-Path -LiteralPath $python)) {
    if (Test-Path -LiteralPath '.venv-structural') { throw 'Incomplete environment. Use a fresh directory.' }
    & uv venv --python 3.12 .venv-structural
    if ($LASTEXITCODE -ne 0) { throw 'uv could not create the Python 3.12 environment.' }
}
& $python -c "import sys, sysconfig; print(sys.version); sys.exit(0 if sys.version_info[:2] == (3, 12) and sysconfig.get_platform() == 'win-amd64' and sys.prefix != sys.base_prefix else 1)"
if ($LASTEXITCODE -ne 0) { throw 'Use a dedicated Python 3.12 Windows x64 virtual environment.' }

# Use the same Windows identity lookup as the runner. Exclusive create protects
# an existing policy even if two installs race. No host or credential is shipped.
if ($Standalone) {
    & $python -c @'
from structural.execution import execution_identity
import json
identity = execution_identity()
with open('execution-policy.local.json', 'x', encoding='utf-8') as f:
    json.dump(dict(allowed_host=identity['host'], allowed_account=identity['account']), f, indent=2)
'@
    if ($LASTEXITCODE -ne 0) { throw 'Could not create the new local policy.' }
}
& $python -c "from structural.execution import require_compute_host; print('Authorized role:', require_compute_host()['role'])"
if ($LASTEXITCODE -ne 0) { throw 'Compute policy refused this host or account. Keep the policy unchanged.' }

& '.\structural-fea-environment\setup-structural.ps1' -Python $python
& uv pip check --python $python
if ($LASTEXITCODE -ne 0) { throw 'The installed Python packages are inconsistent.' }
& '.\structural-fea-environment\solver\install-solver.ps1'
$env:KURTSFEM_CCX = Join-Path $PSScriptRoot 'structural-fea-environment\solver\CalculiX-2.23.0-win-x64\bin\ccx_MT.exe'

$stamp = [DateTime]::UtcNow.ToString('yyyyMMdd-HHmmss-fff')
$run = Join-Path $PSScriptRoot "test-evidence\installation-$stamp"
New-Item -ItemType Directory -Force -Path (Split-Path -Parent $run) | Out-Null
Write-Output "Verification folder: $run"
& $python .\tools\verify_mechanical_pipeline.py --output $run | Out-File -LiteralPath "$run.log" -Encoding utf8 -NoClobber
if ($LASTEXITCODE -ne 0) { throw "Mechanical verification failed. Keep $run and $run.log for diagnosis." }
$summary = Get-Content -LiteralPath "$run\verification-summary.json" -Raw -Encoding UTF8 | ConvertFrom-Json
if (!$summary.all_passed -or @($summary.solid_fixtures.PSObject.Properties).Count -ne 5 -or
    $summary.beam_benchmarks.Count -ne 6) { throw 'Missing or failed benchmarks.' }

# Read the actual CalculiX output via the viewer, without opening a window.
& $python -m fempost info "$run\tension" --out "$run\viewer-info.json"
if ($LASTEXITCODE -ne 0) { throw "Viewer could not read $run\tension." }
$info = Get-Content -LiteralPath "$run\viewer-info.json" -Raw -Encoding UTF8 | ConvertFrom-Json
if ($info.mesh.elements -ne 16 -or !$info.frames[-1].fields.DISP -or !$info.frames[-1].fields.STRESS) {
    throw 'Expected the 16-element tension mesh with displacement and stress fields.'
}
Write-Output 'PASS: 5 solid checks, 6 beam checks, viewer read tension mesh and fields.'
Write-Output "Results: $run\verification-summary.json"
Write-Output "Viewer example: $run\tension"
