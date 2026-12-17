# KurtsFEM for Windows

Prepare a quadratic tetrahedral mesh from a STEP solid, run a static CalculiX input deck, and inspect the mesh, loads, displacements, stresses and solver progress. The included examples generate their own geometry and loads. Units are N, mm and MPa.

## Start with Claude Code

Open [Claude Code](https://code.claude.com/docs/en/quickstart) in a writable folder. On your own computer, paste the following if you authorize installation and the example solves.

```text
Install KurtsFEM on my independent Windows x64 PC. Check Git and uv first.
Clone https://github.com/kazzurt/kurtsFEM_windows.git at tag v2026.12.17.1
into a new folder. Read WINDOWS-SETUP.md and review the install scripts.
I authorize this PC and my account to run the supplied examples locally.
Use native PowerShell and Install-Structural.ps1 -Standalone. If a managed
policy exists, stop and explain it. Keep all integrity checks enabled.
Check all five solid cases, six beam cases and the viewer readback.
Report the Git commit, Python and solver versions, pass counts, tension
displacement in mm and the exact command to view the result. If anything
fails, preserve the logs and show the first error.
```

For manual installation, follow [Windows setup](WINDOWS-SETUP.md). All source is available here. GitHub sign-in is unnecessary.

## First example

A successful install checks five solid examples covering tension, bending, frictionless contact at two stiffnesses, and pretension. Six beam examples compare fixed and rotationally restrained cantilevers with closed-form solutions. The viewer reads the generated tension result.

For the tension example the analytical extension is **0.004878 mm** under 1,000 N, and the axial stress is **10 MPa**. The bar is 100 mm long with cross-section 100 mm² and elastic modulus 205,000 MPa. The examples check software behavior. A load rating requires separate evidence about the design, loads, supports, material properties and failure modes.

## Work with an input deck

After setup, open PowerShell at the repository root. These commands write a new deck, solve a copy in a fresh folder and open the result. Use new names for subsequent runs.

```powershell
$py = '.\.venv-structural\Scripts\python.exe'
& $py -m structural example tension .\bar.inp
if ($LASTEXITCODE) { throw 'Example creation failed' }
& $py -m structural solve .\bar.inp --output .\runs\bar-01
if ($LASTEXITCODE) { throw 'Check the solver logs before continuing' }
& $py -m fempost gui .\runs\bar-01
```

For your own analysis, substitute a self-contained static `.inp` with one or more `*STEP` blocks, material and section definitions, boundary conditions, loads and ASCII FRD output requests. Expand external includes before running. The runner expects a duration of 1 for each step unless you provide `--step-times` with one duration per step. The defaults are two threads and a 600-second timeout. Preserve each run folder with its deck, native output, logs and run manifest. Solver completion alone does not verify a model.

### Start from STEP

```powershell
& $py -m structural mesh .\part.step --size-mm 2 --output .\runs\mesh-01
```

The target size above is an example. Inspect the resulting `mesh.inp` and `mesh.json`. The mesher exports C3D10 volume elements, named solid sets, bounds and minimum Jacobian determinants. It does not assign materials, interactions, supports or loads. Check dimensions and interfaces before adding those definitions and step controls to a copy. Confirm mesh adequacy by refining the responses of interest.

### Inspect and export results

```powershell
& $py -m fempost info .\runs\bar-01
& $py -m fempost render .\runs\bar-01 --field ux --out .\displacement.png
& $py -m fempost export .\runs\bar-01 --vtu .\bar.vtu
```

The viewer distinguishes nodal display values from integration-point data. Its mesh and stress indicators are heuristics. Verify reactions, local resolution and convergence independently. External acceptance claims are treated as unverified.

### Components

- [Static solver and native file readers](structural/backends/calculix.py)
- [STEP meshing](structural/mesh.py) and [beam element routines](structural/beam_element.py)
- [Synthetic verification cases](tools/verify_mechanical_pipeline.py)
- [Results viewer](fempost/app.py) and [solver history](fempost/convergence.py)

The [solver installer](structural-fea-environment/solver/install-solver.ps1) retrieves a pinned [CalculiX Windows build](https://github.com/calculix/CalculiX-Windows/tree/60c9a10b350ec813f4d493098f47f7a8b96cd276) separately. Keep its upstream license and notices with the installation.
