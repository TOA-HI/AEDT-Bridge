---
name: aedt-bridge
description: Use AEDT Bridge to run and monitor headless Ansys Electronics Desktop jobs, check HFSS or Q3D exports, and recover a job or a Codex or DSH review after a session ends.
---

# AEDT Bridge

Run `aedt-bridge` or `python -m aedt_bridge` with Python 3.10 or later on the host where the project paths resolve. Use the installed package without `PYTHONPATH`. For an uninstalled checkout, set it to the checkout’s `src` directory for the current process only.

## Choose the operation

| Task | Start here |
|---|---|
| Resume a job or follow a long run | [Job supervision](references/supervision.md). Run `list JOBS_DIR` and check `status` before submitting anything. |
| Check saved exports offline | [Job and evidence formats](references/jobs.md). Run `verify JOB EVIDENCE` without AEDT. |
| Run a PyAEDT script | [Script guide](references/scripts.md) and [job supervision](references/supervision.md). Use the official PyAEDT APIs for modeling. |
| Add an HFSS setup or change a wall | [HFSS edits](references/edits.md). Confirm the intended model and inspect the existing assignments. |
| Investigate warnings, errors or missing results | [Failure handling](references/recovery.md). Inspect the original files before retrying. |
| Check or request a review in Codex or DSH | [Session review](references/wakeup.md). Use `wake-status` for an existing request and `wake-check` to preview a new one. |

An ended session or missing receipt can leave a job running. Recover the original job and observer first. Use `watch-status` for an existing observer, `watch` for unattended verification and `audit` to recheck a completed job. Only the authorized session owner can request a follow-up from a model.

## Live jobs

1. Run `doctor` to find the intended AEDT release. Live work requires a license and embedded scripting. Check the available budget and scratch space. Use `--exe PATH` to choose a native installation when needed.
2. Confirm the source is trusted, closed and self-contained. Leave locks and running desktops alone. To inventory an unfamiliar project, use `inspect JOB --out NEW_DIR` with an empty `steps` list.
3. Use the exact names from the inventory. Check the setup, variation, units and acceptance criteria against the study. Write strict JSON, consult `schema` and run `plan JOB`. Identify consequential edits and any missing criteria before proceeding.
4. Choose a fresh destination for each operation. Use `validate` to check edits, `extract` to read an unchanged solved project, `submit` for an authorized background job and `solve` for a deliberate foreground solve. Never start a second backend after a script failure.
5. Save receipts with `--json-out NEW_FILE` where available. Keep them outside the job and evidence directories. If writing a receipt fails, follow [receipt recovery](references/supervision.md#save-and-recover-receipts).

## Review the result

Check `result.json`, `inventory.json`, `diagnostics.json` and the step results. Run `diagnose RUN_DIR` for solver messages. Compare `saved_settings` with the requested limits, mode count, mesh operations, units and native convergence data. Identify any settings the reader could not confirm. Acceptance thresholds alone leave the model unchanged.

Read `review_required`, `signals` and `mesh_files` even on exit 0. Cite the relevant file and line for significant findings. A warning alone cannot identify the correct boundary condition. For another extraction, point a new job at the solved copy and omit edits and variables.

Report the data source, design and setup, measured values with units, failed or missing checks and output location. Distinguish export integrity, numerical convergence and physical validity. A generic step remains unchecked. Closely spaced modes may require field data to establish their identity.
