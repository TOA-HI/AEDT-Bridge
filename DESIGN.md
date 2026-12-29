# Architecture

AEDT Bridge runs one job at a time per worker. A job describes the project, the order of the setups and the checks to apply to the exported data. The same checks work with a PyAEDT script, a native AEDT batch run or [saved exports](docs/usage.md#quickstart).

[PyAEDT](https://aedt.docs.pyansys.com/version/stable/Getting_started/versioning.html) handles model construction and solver settings. The calling program decides when to run another job. For example, in a [multi-step eigenmode search](examples/README.md#finding-30-eigenmodes-overnight), the bridge checks the exported frequencies and convergence. The study script chooses the lower bound for the next solve.

## Job events and scheduling

```mermaid
flowchart LR
    accTitle: How a script or AI agent handles an AEDT job
    accDescr: The caller submits one job. The worker runs AEDT and records progress and results. After reading the report and optional watchdog review, the caller can continue, correct a known issue or pause for engineering review.
    S(["Rule-based<br/>script"]) --> W["AEDT Bridge<br/>worker"]
    A(["Adaptive<br/>AI agent"]) --> W
    W <--> E["Ansys<br/>AEDT"]
    W --> R[("Events and<br/>results")]
    R -->|report| D{"Caller<br/>decides"}
    R -.-> V["Optional<br/>watchdog"]
    V -.-> D
    D --> N["All clear<br/>Proceed or finish"]
    D --> F["Known fix<br/>Correct and verify"]
    D --> H["Unclear result<br/>Pause for review"]
    classDef core fill:#075E62,stroke:#40A1A1,color:#fff
    classDef neutral fill:#EFF4FB,stroke:#6784A5,color:#183955
    classDef go fill:#E0F6EA,stroke:#23875A,color:#0B5437
    classDef fix fill:#FFF2CF,stroke:#BB780B,color:#6F4200
    classDef stop fill:#FDE9EC,stroke:#CD4E66,color:#8B1831
    class W core
    class R,E,V,D neutral
    class N go
    class F fix
    class H stop
    linkStyle 7 stroke:#209669,stroke-width:2px
    linkStyle 8 stroke:#CC880E,stroke-width:2px
    linkStyle 9 stroke:#D94C64,stroke-width:2px
    classDef fixed fill:#E3F0FF,stroke:#3675BF,color:#144E8B
    classDef adaptive fill:#F1EAFF,stroke:#8964C2,color:#592695
    class S fixed
    class A adaptive
    linkStyle 0 stroke:#3675BF,stroke-width:2px
    linkStyle 1 stroke:#8964C2,stroke-width:2px
```

A batch job runs the setups in dependency order on one working copy. Each step finishes its checks before the next begins. For a supervised Python job, the script controls the sequence of AEDT operations.

| Event | Saved state | How to follow the job |
|---|---|---|
| Worker starts | Job ID, owner and `claimed` event | Save the launch receipt. Optionally attach a [watchdog](docs/watchdog.md). |
| Worker runs | Heartbeats, progress samples and health changes | Read `status`. Check the last solver pass or log entry for progress. |
| Worker finishes | Reports, `resume.json`, a `finished` event and `finished.json` | Read `report` for the result, checks and warnings. |
| Watchdog finishes | An independent audit in a separate directory | Read `watch-status` and the final review. |

A script can stop on any warning. An agent can inspect the warning and choose a remedy within the study’s limits. For instance, if an export failed and the saved solution is intact, `extract` can recover the data without another solve. See [failure handling](skills/aedt-bridge/references/recovery.md).

## Execution modes

| Mode | Who controls AEDT | Typical use |
|---|---|---|
| Native batch | The bridge starts AEDT for each operation. | Inspect a project, validate changes, solve named setups or export saved results. |
| Python script | A trusted script starts its own desktop and writes the exports. | Create a model or change solver settings through PyAEDT. |
| Offline replay | No AEDT process runs. | Check archived results or test job recovery. |

The CLI or Python caller selects the execution mode. A JSON job cannot select a script. If the script fails, the worker records the failure and leaves the working copy available for inspection.

The native backend uses the [AEDT command line](https://ansyshelp.ansys.com/public/Views/Secured/Electronics/v261/en/Subsystems/HFSS3DLayout/Content/GettingStarted/RunningANSYSElectronicsDesktopfromacommandline.htm). The Linux `ansysedtng` launcher uses a different set of commands and is unsupported. For interactive clients, see [Ansys PyAEDT MCP](https://github.com/ansys/pyaedt-mcp) and [related projects](docs/related-projects.md). The packaged [agent skill](skills/aedt-bridge/SKILL.md) follows the [Agent Skills specification](https://agentskills.io/specification).

## Local worker lifecycle

`submit` reserves a new directory, copies the job specification and records input hashes. A worker claims the directory by creating `owner.json` exclusively. It verifies the inputs, runs the job under `run/` and writes `finished.json` last.

For [script jobs](skills/aedt-bridge/references/scripts.md), the worker saves a copy of the source and runs it in a separate Python process. It records the interpreter, exit code and logs. Install the script’s dependencies in that environment before submission.

Three commands read a job at different levels of detail.

- `status` checks the completion marker against the report and handoff records. It checks their hashes when available.
- `report` also verifies the contents of exports that passed their checks.
- `audit` repeats the numerical checks and reviews diagnostics, ownership and heartbeat history.

A reader can see the previous snapshot or an `unknown` result while the worker publishes new files. Readers leave locks and job records intact. Preserve the relative directory layout when archiving a job. A trusted baseline is necessary for a meaningful hash comparison.

The optional [review connector](docs/wakeup.md) compares the watchdog report with a fresh audit. A separate process owns the agent session and records a reservation in a local SQLite ledger before requesting a review. Each reservation covers one job and platform. If the reply is lost, the owner can check the original history where available. The worker itself makes no model calls.

## Source layout

| Module | Responsibility |
|---|---|
| `jobs.py` | Parse job files and order setup dependencies. |
| `supervisor.py`, `_worker.py`, `monitor.py` | Stage inputs, claim the job, track progress and publish reports. |
| `runner.py`, `process.py` | Run native AEDT commands, enforce timeouts and capture logs. |
| `embedded.py` | Generate AEDT scripts for inventory, edits, validation and export. |
| `script.py` | Run a caller-supplied Python script and check its output. |
| `adapters/` | Validate adapter options, export results and check solver data. |
| `watchdog.py`, `audit.py` | Monitor a job and independently check the saved results. |
| `wakeup/` | Prepare review requests and track delivery to Codex or DSH. |

The native runner can retry a preparation or export script up to three times after a recognized license shortage. This requires `license_retries` and an unlocked working copy. Batch solves and user-supplied Python scripts have no automatic retry.

## Extend a saved report without changing the runner

A custom adapter can reuse the CSV reader. This example adds a 3 dB minimum peak gain to the existing row and column checks. Register it in the calling Python process before loading the job.

```python
import csv
from aedt_bridge import Adapter, BridgeError, register
from aedt_bridge.adapters import report

def read_gain(step, folder, steps):
    result = report.read(step, folder, steps)
    with (folder / "report.csv").open(encoding="utf-8-sig", newline="") as stream:
        peak = max(float(row["Gain [dB]"]) for row in csv.DictReader(stream))
    if peak < 3.0:  # Illustrative project requirement
        raise BridgeError("gain_below_target", f"Peak gain {peak} dB")
    return dict(result, peak_gain_db=peak)

def validate_gain(step, steps):
    report.validate(step, steps)
    if "Gain [dB]" not in step.options["numeric_columns"]:
        raise BridgeError("invalid_job", "Gain [dB] must be a checked column")

register("gain_check", Adapter(validate_gain, report.export, read_gain))
```

Registration applies to the current process. A detached worker loads the built-in registry. For a new built-in adapter, update the registry, [job schema](src/aedt_bridge/job.schema.json) and tests together.

An exporter must be a self-contained function in a trusted Python source file. The bridge copies its source into the embedded interpreter. The function receives the AEDT design object, the step dictionary and the export directory. Write outputs at the top level of that directory alongside the journal and process log.

An optional `collect(step, project, folder)` callback can copy additional solver files. Readers return JSON-compatible values or raise `BridgeError` when a check fails.

See the [roadmap](docs/roadmap.md) for planned work.
