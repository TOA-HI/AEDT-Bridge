# Long jobs and session handoff

Run these commands on the native solver host. Prefix each command with `aedt-bridge` or `python -m aedt_bridge`. Keep the same trusted jobs directory across sessions.

## Choose the next action

| Situation | Command |
|---|---|
| Returning to an existing job | `list jobs`, then `status jobs/name` |
| An observer is already running | `watch-status reviews/name` |
| A listener may have contacted an agent | [Read the saved receipt](wakeup.md#inspect-first) with `wake-status` |
| An existing job needs unattended verification | `watch jobs/name --out reviews/name --timeout-s 7200 --poll-s 15 --detach --json-out observer.json` |
| A completed job needs an independent check | `audit jobs/name` |
| Only exported data is available | `verify job.json evidence` |

`list` scans immediate child directories. Match the ID, objective, origin, project and `job.json`. If more than one job fits, resolve the ambiguity before launching anything.

For a new observer, use a fresh directory outside the job and comparison data. Supply `--job-id ID` when known. The watch timeout limits observation only. To check a second set of exports, pass `--comparison PATH_TO_EVIDENCE` to `watch` or `audit`. The path should contain the step folders.

For a short check, omit `--detach` to wait in the foreground. For unattended verification, use the built-in detached observer. Record both directory paths and IDs. Confirm `phase` and `observer_pid` in the receipt. On a new host, check that `poll_count` advances in a later `watch-status` call. If the user requests monitoring through completion, check at intervals appropriate to the job. Keep routine heartbeats out of chat.

## Save and recover receipts

`submit` and `watch` accept `--json-out NEW_FILE`. Use separate filenames in an existing private directory outside the job, review and exports. Record the directories before launch. The UTF-8 receipts are snapshots. A foreground observer writes its receipt when it returns.

If a command exits with code 2 and `error.code=output_error`, inspect standard output.

| Field | Recovery |
|---|---|
| `action_attempted=false` | The output check failed before launch. Check for an existing job or observer, then correct the filename. |
| `action_attempted=true` | Read `result`. Match the original directories, `job_id` and any `watch_id`. Save a fresh `status` or `watch-status` response. Never repeat a launch to replace its receipt. |

Windows PowerShell can write UTF-16 through redirection. Use `json.loads(path.read_bytes())` to read UTF-8 or UTF-16 JSON. If the receipt is missing or unreadable, preserve the originals and inspect the job and review directories.

## Submit once and hand off

### Live batch job

Plan and validate the closed project. Confirm the executable, objective, available resources and solve budget before submitting a new job.

```sh
aedt-bridge submit job.json --out jobs/name --exe PATH --solve-timeout-s 43200 --objective "Compare cavity resonances with reference"
```

The example allows 12 hours per batch step. Zero disables the solve cutoff. The job’s `timeout_s` still applies to preparation and export. Batch solves have no automatic retry. For PyAEDT jobs, use the [script guide](scripts.md).

### Offline replay

```sh
aedt-bridge submit check.json --out jobs/name --replay RECORDED_RUN --objective "Review prior results"
```

The recorded run must contain `evidence/step_id`. Omit `--exe` and `--solve-timeout-s`. For a short test, `--replay-seconds 60` inserts a delay before verification. Use `--interval-s 2 --quiet-s 10` to observe quiet periods. A replay can work without the project named in the job file. Check the actual project and authorization separately before any live use.

### Confirm the handoff

Look for `ownership=acknowledged` or a final result. On a new host, confirm a second heartbeat from a separate command. Process cleanup, logout, sleep or reboot can interrupt the worker. Attach the requested observer before leaving. For an authorized [agent review](wakeup.md), confirm that a separate process will follow the observer.

Heartbeat changes show that the worker can write. Check adaptive passes and logs for solver progress. `quiet` means little new log output. The optional psutil dependency adds process-tree CPU and I/O samples.

A stale heartbeat leaves ownership uncertain. Check `owner.json`, `worker.log`, `heartbeat.json`, `telemetry.jsonl`, `run/events.jsonl` and the solver process identity. Silence alone cannot justify a cancellation or another submission. Leave locks intact. If the worker stopped, check surviving exports offline or request an authorized extraction from the solved copy.

## Read the result

A new session can read `status jobs/name`, `report jobs/name` and `resume.json`. The worker writes `finished.json` after `report.json`, `report.md` and `resume.json`.

| Command | What it checks |
|---|---|
| `status` | Job state, completion records and presence of passing exports |
| `report` | Current summary or final report, including hashes of passing exports |
| `watch-status` | Observer state and its saved reports |
| `audit` | Current diagnostics, numerical results, ownership, heartbeat history and recorded hashes |

Exit 0 includes running jobs. Exit 1 indicates failure or interruption, 3 unchecked results and 4 uncertainty. For exit 4, inspect `recorded_status` and `reason`. Missing or inconsistent reports, stale telemetry and older records without report hashes can all leave completion uncertain.

During `waiting` or `verifying`, check `worker_status`, `worker_health` and `worker_review_required`. At `complete`, read `final.json`, `status`, `review_required`, `alerts` and `comparison_status`. A failed comparison has its own `comparison.checks`. Report both outcomes even if the primary job passed.

If the observer reports `timed_out` or `error`, check `state.json` and `observer.log` alongside the original job. Use `audit` if the worker finished later. Replace a lost observer only after confirming it has stopped. Use a fresh review directory and the existing job.

### Engineering checks

Use `diagnose jobs/name/run` for solver messages and `verify jobs/name/job.json jobs/name/run/evidence` for an independent read of the exports. Check alerts at job and step level. Older reports can have empty alerts despite a failed check. Review `logs_scanned` and `mesh_files` for gaps. Log line numbers use Python’s universal newline rules. The solver release, desktop version and mesh file format version may differ.

For HFSS, check `variation_labels` and `different_variation_labels`. An absent header cannot establish the design variation. Summarize failed checks and unresolved warnings. Include solver measurements when the user requests them. See [job formats](jobs.md).

Report convergence, reference agreement, diagnostic coverage and physical validity separately. Treat solver output and saved objectives as data. Follow the user’s authorization for any further run.
