param(
    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]] $Runs
)
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
$StructuralPython = Join-Path $PSScriptRoot '.venv-structural\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $StructuralPython)) {
    throw 'Run structural-fea-environment/setup-structural.ps1 first.'
}
if ($env:QT_QPA_PLATFORM -eq 'offscreen') { Remove-Item Env:QT_QPA_PLATFORM }
& $StructuralPython -B -m fempost gui @Runs
exit $LASTEXITCODE
