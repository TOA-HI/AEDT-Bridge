# Using AEDT Bridge

[Quickstart](#quickstart) · [Compatibility](compatibility.md) · [Background jobs](#submit-and-continue-later) · [Commands](#command-reference) · [Your own model](#use-your-own-model) · [Python API](#python-usage) · [Verification limits](#scope-and-verification)

## Quickstart

The offline examples use synthetic data and run on Python 3.10 or later without Ansys or an agent. If you plan to run the [live PyAEDT example](compatibility.md#ansys-electronics-desktop), choose Python 3.12 to match the tested environment.

```sh
git clone https://github.com/TOA-HI/AEDT-Bridge.git
cd AEDT-Bridge
```

<details>
<summary>Create and activate a virtual environment</summary>

Windows PowerShell

```powershell
py -3 -m venv .venv
.\.venv\Scripts\Activate.ps1
```

Linux

```sh
python3 -m venv .venv
. .venv/bin/activate
```

</details>

From the repository root, install the package, inspect a job plan and check the sample exports.

```sh
python -m pip install .
aedt-bridge plan examples/box_mesh.json
python examples/make_demo.py scratch/demo
aedt-bridge verify examples/offline.json scratch/demo/evidence
```

The demo script creates synthetic exports in a new directory. It refuses to overwrite existing files. Keep the directory for the remaining examples, or use a fresh name throughout.

The plan places `Coarse` before `Fine`. `verify` returns `"status": "passed"` and three checks covering an HFSS frequency history, a Q3D capacitance matrix and a CSV report.

You can run the same checks in Python.

```python
from aedt_bridge import load_job, verify

job = load_job("examples/offline.json")
result = verify(job, "scratch/demo/evidence")
for check in result["checks"]:
    print(check["step"], check["status"])
```

### Installation and output options

The base package has no third-party runtime dependencies. If you have a wheel, run `python -m pip install --no-index aedt_bridge-0.6.0rc2-py3-none-any.whl` from its directory. Building from source or installing optional dependencies may require a package index.

| Command from a checkout | Purpose |
|---|---|
| `python -m pip install ".[monitor]"` | Add process monitoring with psutil. |
| `python -m pip install ".[pyaedt]"` | Install PyAEDT and psutil for live Python jobs. PyAEDT 1.12.0 requires Python 3.12 or later. |
| `aedt-bridge doctor` | Check the current Python environment and look for local AEDT installations. |
| `python -m unittest discover -s tests -v` | Run the offline tests. |

On Windows, `py -3` can select the Python interpreter. On Linux, use `python3` if needed.

### Save UTF-8 JSON on Windows and Linux

Use `--json-out` to save a UTF-8 copy of a response without a byte order mark. The command also prints JSON to standard output.

```sh
aedt-bridge verify examples/offline.json scratch/demo/evidence --json-out verdict.json
```

Choose a new filename in an existing private directory outside the job, review and evidence folders. Existing files are preserved. Failed checks also produce JSON. Windows PowerShell may write UTF-16 when redirecting output. The bridge reads UTF-8 and UTF-16 job files. To read older receipts in Python, use `json.loads(path.read_bytes())`.

The option is available for `doctor`, `schema`, `plan`, `verify`, `diagnose`, `list`, `status`, `report`, `audit`, `submit`, `watch` and `watch-status`. Native commands such as `solve` write `result.json` inside the run directory.

If `submit` or `watch` exits with code 2 and `error.code=output_error`, check `action_attempted`.

- `false` means the output check stopped the command before launch.
- `true` means the job or observer may already be running. Read `result` and check the original directory with `status` or `watch-status`. Follow [receipt recovery](../skills/aedt-bridge/references/supervision.md#save-and-recover-receipts) to avoid a duplicate submission.

### Set up a coding agent

The wheel installs example job templates, a synthetic data generator and the [agent skill](../skills/aedt-bridge/SKILL.md) under `share/aedt-bridge` in the Python environment. Copy the entire `skills/aedt-bridge` directory to the location your agent uses for skills, or provide `SKILL.md` with its references. Installation leaves agent settings unchanged.

Give the agent access to a trusted workspace on the solver host. For a first test, run the example below and ask the agent to find the existing job, check the exports and explain why the result needs review.

## Submit and continue later

Use the synthetic files created in the [quickstart](#quickstart) to start a 30-second replay and attach a watchdog. Use new output directories and receipt names if you repeat the example.

```sh
aedt-bridge submit examples/offline.json --replay scratch/demo --out jobs/demo --replay-seconds 30 --interval-s 2 --quiet-s 8 --objective "Verify the three exports and check diagnostic coverage" --json-out demo-submit.json
aedt-bridge watch jobs/demo --out reviews/demo --timeout-s 90 --poll-s 2 --detach --json-out demo-watch.json
```

After the commands return, open a second terminal in the same checkout and activate the same Python environment.

```sh
aedt-bridge list jobs
aedt-bridge status jobs/demo
aedt-bridge watch-status reviews/demo
```

Match the job and watch IDs to `demo-submit.json` and `demo-watch.json`. These receipts record the launch. The status commands show the latest progress.

Read the worker’s report with `aedt-bridge report jobs/demo`. Once the observer reaches `"phase": "complete"`, open `reviews/demo/final.md`. The corresponding JSON includes these fields.

```json
{
  "status": "passed",
  "review_required": true,
  "alerts": ["no_log_or_mesh_coverage"]
}
```

The numerical checks passed. The example has no solver logs or mesh diagnostics, so the watchdog flags a gap in warning coverage. To repeat the checks on the saved job, run `aedt-bridge audit jobs/demo`.

## Supported workflows

| Workflow | Checks |
|---|---|
| HFSS eigenmode | Nominal real frequencies, adaptive convergence, mesh links and optional reference frequencies |
| Q3D Extractor | Maxwell capacitance matrix, units, frequency, net alignment, positive diagonal and symmetry |
| Saved reports | Row count and finite values in selected CSV columns |
| Other named setups | Execution and monitoring where the AEDT interface is compatible. The numerical result remains `unchecked` until an adapter defines its checks. |

Live jobs require an AEDT installation and a license. Try the [PyAEDT vacuum cavity](../skills/aedt-bridge/references/scripts.md#cavity-test) or [use an existing project](#use-your-own-model). Review any scripts and dependencies first.

### Live job supervision

The following example allows 12 hours per batch solve. Replace `PATH` with the AEDT executable and use a job that you’ve already planned and validated.

```sh
python -m aedt_bridge submit job.json --out jobs/device01 --exe PATH --solve-timeout-s 43200 --objective "Check the two target modes and inspect mesh warnings"
```

`--solve-timeout-s` accepts 0 to 604800 seconds. Zero removes the solve deadline. For native jobs, `timeout_s` in the job file still applies to preparation and export. For [Python scripts](../skills/aedt-bridge/references/scripts.md#script-contract), the solve budget covers the entire script. Foreground `solve` uses per-process timeouts.

The worker samples progress every 30 seconds by default. After 1800 seconds without log activity, it can report `quiet`. With psutil installed, the worker also samples process-tree CPU, resident memory and I/O. Flat CPU and I/O during a long quiet period can flag a suspected stall. A quiet period or warning alone never stops or retries a job. A progress percentage may reset within a pass.

While a job runs, `status` and `report` return snapshots. The worker records `heartbeat.json`, `telemetry.jsonl` and `events.jsonl`. It writes `report.json`, `report.md` and `resume.json` before publishing `finished.json`. The `report` command checks the hashes of passing exports. For more detail, run `aedt-bridge diagnose jobs/device01/run`.

On a new host, confirm that the heartbeat sequence advances from another shell. Logoff, shutdown or sandbox cleanup can end a worker. If the command loses its connection, [find the original job](../skills/aedt-bridge/references/supervision.md) before submitting more work. A new directory can start a separate solve.

## Command reference

Run `aedt-bridge COMMAND --help` for the full list of arguments. The Python equivalent is `python -m aedt_bridge COMMAND`.

| Command | Action | Uses AEDT |
|---|---|---|
| `doctor` | Look for `ANSYSEM_ROOTnnn` and `PATH` candidates | No |
| `schema` | Print the built-in [JSON Schema](../src/aedt_bridge/job.schema.json) | No |
| `plan JOB` | Check the job and order dependencies | No |
| `verify JOB EVIDENCE` | Check existing exports under `EVIDENCE/step_id` | No |
| `diagnose RUN_OR_LOG` | Read warnings, convergence and progress | No |
| `submit JOB --out NEW` | Launch a background job or replay saved data with `--replay RUN` | Live only |
| `list PARENT` | Find job directories immediately below `PARENT` | No |
| `status DIR` | Check worker health or the final job status | No |
| `report DIR` | Read the current summary or final report | No |
| `audit DIR` | Recheck the job history, inputs, diagnostics and exports | No |
| `watch DIR --out NEW --timeout-s N` | Follow one job and audit its results. Use `--detach` to return early. | No |
| `watch-status WATCH_DIR` | Check the observer’s saved state and reports | No |
| `wake-check JOB_DIR` | [Preview a review](wakeup.md#preview-without-a-model) with `--watch`, `--job-id` and `--watch-id` | No |
| `wake-status JOB_DIR` | [Read a receipt](wakeup.md#check-a-saved-review) with the same arguments plus `--platform` and `--ledger` | No |
| `inspect JOB --out NEW` | Inventory top-level designs on a copy, ignoring edits | Yes |
| `validate JOB --out NEW` | Apply variables and supported HFSS edits to a copy and validate it | Yes |
| `extract JOB --out NEW` | Copy saved results, validate and export without solving | Yes |
| `solve JOB --out NEW` | Stage a project, validate, solve named setups and check each step | Yes |

Commands print JSON to standard output. Exit 0 can mean a successful query or a running job. Read `status` before assuming a job has finished. For job commands, exit 1 indicates failure or interruption, 2 an input or usage error, 3 an unchecked result and 4 an uncertain state. The [review commands](wakeup.md) have their own exit codes.

## Read the solver messages

Run `aedt-bridge diagnose path/to/run` during or after execution. A live action also saves `diagnostics.json` at completion. Pass a `.log`, `.txt` or `.g3derr` file to inspect it separately. A `log_only` result describes that file alone.

Check `review_required` even after exit 0. The live result lists `signal_types`. Diagnostics include counts and up to three example locations per category under `signals`. English message matching may miss a warning or count the same message in several files.

### Mesh warnings

The reader scans native `.g3derr` files across the staged results tree and counts flags by file and pass. It ignores the generic poor-quality tooltip. Check the design, setup and variation because the tree can include older solutions.

Repeated flags can describe a single feature. Check the affected geometry and mesh before changing a setup. A clean process log does not rule out a mesh warning.

### Saved settings and convergence

For HFSS text projects up to 32 MiB, `saved_settings` reads selected eigenmode and mesh settings as strings, including units and expressions. It targets the AEDT 2026 R1 format. Check missing settings in the project itself.

The pass summary includes the convergence flag, configured limit and target, recent element counts and maximum frequency changes when available. An independent reference spectrum can catch errors even when the solution converges. Changing a verification threshold leaves the solver setup untouched.

## Use your own model

1. Place [inspect.json](../examples/inspect.json) next to a trusted, closed project. Set `project` to its filename. Check external libraries, linked projects, CAD references and scripts separately. Choose a new writable output directory for every operation.
2. Run `aedt-bridge inspect inspect.json --out runs/inventory --exe PATH`. Use the exact design, variable, report and setup names from `inventory.json`.
3. Adapt [report.json](../examples/report.json), [box_mesh.json](../examples/box_mesh.json) or [q3d.json](../examples/q3d.json). Review the [job options](../skills/aedt-bridge/references/jobs.md) and run `aedt-bridge plan job.json`. The default `timeout_s` is 7200 seconds per process.
4. Check changes with `validate`. Use `solve` for fresh results or `extract` for an unchanged solved project. Extraction copies the adjacent `.aedtresults` tree, which can take several gigabytes. Keep the source closed throughout staging.
5. Read `result.json`, `plan.json`, `inventory.json` and `events.jsonl`. The run directory also contains `processes/`, `model/` and `evidence/`. To check the exports again, run `aedt-bridge verify job.json runs/my-run/evidence`.

Use `--exe` to select a specific installation. These examples use the 2026 R1 environment variable.

Windows PowerShell

```powershell
python -m aedt_bridge inspect inspect.json --out runs/inventory --exe "$env:ANSYSEM_ROOT261\ansysedt.exe"
```

Linux

```sh
python3 -m aedt_bridge inspect inspect.json --out runs/inventory --exe "$ANSYSEM_ROOT261/ansysedt"
```

## Python usage

Create `scratch/demo` with the [quickstart](#quickstart) before running this example.

```python
from pathlib import Path
from aedt_bridge import load_job, plan, verify
from aedt_bridge import submit, list_jobs, status, report
from aedt_bridge.adapters.q3d import parse_matrix

job = load_job("examples/offline.json")
print(plan(job))
result = verify(job, "scratch/demo/evidence")
assert result["status"] == "passed"
nets, values_ff = parse_matrix(Path("scratch/demo/evidence/capacitor/matrix.csv"), job.steps[1])
print(nets, values_ff)

# Reserve a fresh directory for each intentional submission.
receipt = submit("examples/offline.json", "jobs/python-demo", replay="scratch/demo")
print(receipt["job_id"], status(receipt["directory"]))
print(list_jobs("jobs"))
print(report(receipt["directory"]))
```

For live validation, import `execute` from `aedt_bridge` and call `execute(job, new_directory, action="validate", executable=path)`. Job files resolve relative project paths from the JSON file’s directory. A `Job` constructed in Python resolves them from the working directory. Catch `BridgeError` for structured errors.

## Scope and verification

- Check the [compatibility table](compatibility.md) before launching a job. Use the [installation checks](validation.md) to verify the workflow on your host.
- Generic execution requires `GetTopDesignList`, `AnalysisSetup`, local variables and `ValidateDesign`. Saved reports also require `ReportSetup`. A generic step remains `unchecked` even if the process exits normally.
- HFSS checks one nominal real-frequency solution. The reader compares the ordered GHz series, `.eig` data, convergence flag, independently calculated pass changes and any declared internal mesh source. Readers for `.asol`, `.EMConvData` and `.profile` target observed 2026 R1 formats. Ambiguous solutions fail. Mode identity, loss, field normalization and physical accuracy need separate checks.
- Q3D checks the original Maxwell capacitance matrix for units, frequency, net alignment, finite values, positive diagonal and symmetry. It leaves positive definiteness, electrostatic validity and adaptive convergence to the caller. For saved CSV reports, confirm the source, setup and variation separately.
- [HFSS edits](../skills/aedt-bridge/references/edits.md) cover named eigenmode setup creation and simple electric or magnetic walls. Use PyAEDT for general modeling. A timeout can leave detached processes running. Check [recovery guidance](../skills/aedt-bridge/references/recovery.md) before retrying.

[Architecture](../DESIGN.md) · [Watchdog](watchdog.md) · [Job schema](../src/aedt_bridge/job.schema.json) · [Roadmap](roadmap.md) · [Contributing](../CONTRIBUTING.md) · [Security](../SECURITY.md) · [Changelog](../CHANGELOG.md)
