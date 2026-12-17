# Windows installation and checks

Use native Windows x64, an internet connection and a short, writable folder. The installation runs on the computer where you start it. Use the [Claude Code prompt](README.md#start-with-claude-code) or follow the manual steps below.

## 1. Check prerequisites

Run `git --version` and `uv --version` in PowerShell. Claude Code is optional. Install just the tools you need that are missing, then reopen PowerShell.

```powershell
winget install --id Git.Git -e --source winget
winget install --id astral-sh.uv -e
winget install --id Anthropic.ClaudeCode -e
```

Alternate installation methods are available from [Git](https://git-scm.com/install/windows), [uv](https://docs.astral.sh/uv/getting-started/installation/) and [Claude Code](https://code.claude.com/docs/en/quickstart).

## 2. Get the code

Use a new destination for a fresh installation. These commands check out a specific release. Git's detached HEAD message is expected.

```powershell
git clone --depth 1 --branch v2026.12.17.1 https://github.com/kazzurt/kurtsFEM_windows.git StructuralFEA
if ($LASTEXITCODE) { throw 'Clone failed. Stop here.' }
Set-Location -LiteralPath .\StructuralFEA
git rev-parse HEAD
```

## 3. Install and verify

Review the [installer](Install-Structural.ps1), [environment setup](structural-fea-environment/setup-structural.ps1) and [solver download](structural-fea-environment/solver/install-solver.ps1). Use this command only for an independent installation where you authorize the current Windows computer and account to run solves.

```powershell
powershell.exe -NoProfile -ExecutionPolicy RemoteSigned -File .\Install-Structural.ps1 -Standalone
```

This creates `execution-policy.local.json` with your computer and account and refuses to replace an existing policy. Keep it local. Managed installations should follow their operator's instructions. The installer uses [uv](https://docs.astral.sh/uv/guides/install-python/) to obtain Python 3.12 if necessary. It syncs the dedicated `.venv-structural` environment, verifies the CalculiX 2.23 download, binaries and license, then runs the numerical examples.

Look for this line followed by two full paths.

```text
PASS: 5 solid checks, 6 beam checks, viewer read tension mesh and fields.
```

The new `test-evidence\installation-*` directory contains `verification-summary.json` and `viewer-info.json`. Check that `all_passed` is true. The tension example has 141 nodes, 16 elements and about 0.004878 mm tip extension.

## 4. Open the verified example

After a successful installation, run the following from the repository root.

```powershell
$run = Get-ChildItem .\test-evidence -Directory -Filter 'installation-*' | Sort-Object Name -Descending | Select-Object -First 1
& .\.venv-structural\Scripts\python.exe -m fempost gui (Join-Path $run.FullName 'tension')
```

Select **Displacement Ux** or **von Mises stress** and check the deformation scale. For additional preparation and reader tests, run `& .\.venv-structural\Scripts\python.exe -m pytest tests -q`. See [the example workflow](README.md#work-with-an-input-deck) for a new solve.

## Troubleshooting

- If a command is missing, reopen PowerShell and check the prerequisite versions.
- If a script or policy blocks execution, keep the policy intact. To recheck your own previously configured installation, omit `-Standalone`. The installer syncs the dedicated environment, so keep unrelated packages elsewhere.
- If a hash, version or download check fails, preserve the first error and review network access. Keep the pins and integrity checks enabled.
- For a failed check, retain the log and matching result directory. Do not treat partial output as a pass. Run records include local paths and host identities. Review them before sharing.
