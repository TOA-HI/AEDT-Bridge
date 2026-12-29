# Failure handling

Start with `diagnose RUN_DIR`. It reads the existing files without launching AEDT. A failed run returns exit 1. Even on exit 0, check `review_required`.

For a single file, use `diagnose FILE.log` or `diagnose current.g3derr`. A `log_only` result covers that file alone. The same AEDT message may appear in several logs. Check the original lines before counting separate incidents.

## Launch and execution

| Symptom | What to check |
|---|---|
| Invalid job or usage error | Compare the job with the schema and project inventory. Correct the selector and run `plan` again. Never substitute a full-project solve. |
| Missing setup | Check the exact name in the inventory. Correct a typo in the job. Create a setup only when the intended settings are known and authorized. |
| Lock or existing destination | Leave locks intact. Check the owner and job status. Use a different directory for a new run. |
| License unavailable | Check for partial results and a running solver. The optional `license_retries` setting allows 0–3 retries of native script launches. It excludes batch solves and supervised Python scripts. |
| AEDT error, missing receipt or timeout | Check the failing process directory, validation and batch logs, available resources and AEDT version. A detached solver may survive a timeout. Leave unrelated processes alone. |

## Mesh and convergence

Check `mesh_files` for the scanned files and flags by pass. The results tree can include older solutions. Match the design, setup and variation before attributing a warning. If a file is incomplete, read it again after the run. Report any gaps in coverage.

A short segment, a poor tetrahedron and a high aspect ratio describe different conditions. Ignore a generic tooltip without a corresponding flag. A repeated flag can describe the same feature across several passes. Locate the affected geometry and compare mesh sensitivity before recommending changes.

For a rising delta or missed convergence target, review the adaptive passes, mesh growth, settings and solution identity. Possible causes include too few passes, unresolved features and closely spaced modes. If `IsConverged` is false despite small final deltas, report both facts and keep the failure.

Stop downstream use after nonconvergence or a mesh-link mismatch. Identify the failing pass or missing mesh source and propose a specific correction. Preserve the physical model and original tolerance unless the user requests a change.

## Results and references

- For a reference mismatch, keep the converged readouts. Check units, geometry, materials, boundary assignments, mode selection and the independent reference. Never change the acceptance target to match the result.
- For ambiguous exports, confirm design, setup, units, variation, pass count and report selections. Preserve the originals. If the saved solution is valid, extract to a fresh directory. Modification time alone cannot identify a solution.
- For supported AEDT 2026 R1 text projects up to 32 MiB, `saved_settings` returns selected HFSS values as strings. Verify consequential changes against the model and native records. Mark missing settings as unknown.
- For `unchecked` results, identify the steps without numerical verification. Request the required export or add a suitable reader before drawing a numerical conclusion.
