# Supervised Python and PyAEDT jobs

Use a trusted, single-file script on the solver host. The cavity example was tested with Python 3.12. From the checkout, install the dependencies in a dedicated environment with `python -m pip install ".[pyaedt]"`. For an uninstalled checkout, install PyAEDT and psutil separately, set `PYTHONPATH` to the absolute `src` directory for the caller and keep that checkout available until the worker finishes.

Run `doctor` in the intended environment. It checks package metadata for the current interpreter. The distribution is called `pyaedt` and the example imports `Hfss` from `ansys.aedt.core`. To check another interpreter, run `python -I -c "from ansys.aedt.core import Hfss"` with its executable. A failed `import pyaedt` alone is insufficient reason to reinstall. License availability requires a separate check.

## Cavity test

This example runs a licensed HFSS solve. Check `python -m aedt_bridge list ../jobs` if the directory exists. Match existing jobs before submitting a new one. Review the script and run `python -m aedt_bridge plan examples/cavity.json`. The script selects AEDT 2026.1 by default. Set `BRIDGE_AEDT_VERSION` to choose a different installation.

From the repository root, submit the authorized job once. Use a new directory outside the checkout.

```sh
python -m aedt_bridge submit examples/cavity.json --script examples/pyaedt_cavity.py --new-project --out ../jobs/cavity --solve-timeout-s 900 --interval-s 2 --quiet-s 45 --objective "Verify the two PEC cavity modes and inspect mesh warnings" --json-out ../cavity-submit.json
```

Once the worker acknowledges the job, attach a watchdog if the user wants unattended verification.

```sh
python -m aedt_bridge watch ../jobs/cavity --out ../reviews/cavity --timeout-s 1200 --poll-s 5 --detach --json-out ../cavity-watch.json
```

Prefix the following commands with `python -m aedt_bridge`.

1. From another shell, read `status ../jobs/cavity` and, if attached, `watch-status ../reviews/cavity`. Match the IDs with the launch receipts and confirm progress. For a failed receipt write, follow [receipt recovery](supervision.md#save-and-recover-receipts).
2. After completion, check `report ../jobs/cavity`, `audit ../jobs/cavity` and `resume.json`. Recheck the exports with `verify ../jobs/cavity/job.json ../jobs/cavity/run/evidence` and run `diagnose ../jobs/cavity/run`.
3. Check the exports against the job’s reference criteria. Summarize the job status, failed checks and warnings. Keep detailed solver output in the local report.
4. For exit 4 or an inconclusive response, inspect the original directory, process log, project lock and worker status. Read again if the worker is still writing reports. Avoid resubmitting after a missed acknowledgement or failed check.

The adaptive CSV may contain trailing all-`NaN` rows up to the pass limit. Compare the final populated row with the native eigenmode export and confirm the pass count in the convergence file. Check for duplicate mesh files before counting defects. A small segment and a poor tetrahedron are different warnings. Saved settings cover only part of a project, and an empty validation log provides no additional evidence.

## Script contract

Pass `--script FILE.py` explicitly. The JSON job supplies the expected project filename and verification steps. With `--new-project`, the script must create the project at the supplied path. Otherwise, the worker copies a closed, self-contained project without its solution tree. Script mode excludes native edits, variable overrides, license retries, `--exe` and replay.

The script starts in `run/model` with three positional arguments in this order.

1. Absolute path to the private project
2. Snapshot of the job JSON
3. Evidence directory

Use a fresh non-graphical desktop and close it in a `finally` block. Save the project and write each step’s exports to `EVIDENCE/STEP_ID`. The cavity example passes a PyAEDT design handle to the eigenmode exporter, which uses AEDT report APIs and release-specific convergence files.

The interpreter defaults to the one that submitted the job. Use `--python PATH` for a different environment. Isolated Python ignores ambient Python paths. Install third-party dependencies in the script environment. The bridge provides its own export helpers. Review the code before launch because the script can access host resources and other projects.

`--solve-timeout-s` covers the whole script, including startup and export. Zero disables the deadline. A timeout can leave a detached solver running. Check process ownership before retrying. Worker heartbeats alone cannot confirm progress in HFSS.

Inspect `run/environment.json`, `run/processes/script-1/process.log`, `run/result.json` and the final report. The fields `origin=live` and `backend=script` describe how the job ran. Check the source of the exports separately. Exit 0 still requires the configured evidence checks. Generic steps remain unchecked.
