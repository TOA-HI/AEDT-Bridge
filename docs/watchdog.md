# Monitoring a job with the watchdog

`watch` follows an existing job and checks the results when the worker finishes. The observer runs locally, uses no solver license and saves its own report. You can attach it while a job is running or after it finishes.

If you already have a completed job and just want to recheck it, use `audit`.

## Quick check

From a checkout with AEDT Bridge installed, try a short offline replay. Use new names for the example directory, job, review and receipts each time.

```sh
python examples/make_demo.py scratch/watchdog
aedt-bridge submit examples/offline.json --replay scratch/watchdog --out jobs/short --replay-seconds 8 --interval-s 1 --quiet-s 2 --json-out short-submit.json
aedt-bridge watch jobs/short --out reviews/short --timeout-s 30 --poll-s 1 --json-out short-watch.json
aedt-bridge watch-status reviews/short
aedt-bridge audit jobs/short
```

The three numerical checks should pass. The report also requests review because the example has no solver logs or mesh diagnostics.

## Attach and leave

By default, `watch` runs in the foreground. Add `--detach` to return after the observer starts. In Python, use `detach=True`.

```python
from aedt_bridge import audit_job, status, watch, watch_status

target = status("jobs/short")
receipt = watch("jobs/short", "reviews/second", timeout_s=120, poll_s=2,
                detach=True, job_id=target["job_id"])
print(receipt["watch_directory"], receipt["status"])
# A later session can call these independently.
observer = watch_status("reviews/second")
if observer.get("phase") == "complete":
    current = audit_job("jobs/short", job_id=target["job_id"])
    print(current["status"], current["review_required"])
```

Keep the job and watch directories separate. Save both IDs and paths for the [next session](../skills/aedt-bridge/references/supervision.md).

| Option | Meaning |
|---|---|
| `--timeout-s` | How long the observer waits for the job, from 1 to 604800 seconds. The solver has its own time limit. |
| `--poll-s` | Seconds between checks, from 1 to 3600. The default is 10. |
| `--job-id` | The expected job ID from the submission receipt. |
| `--comparison` | A separate directory of exports for the same steps. |

The observer measures elapsed time with a monotonic clock. File reads, verification and writing the report can take additional time. A detached launch waits up to 15 seconds for the first observer record. If the command returns without confirmation, check the original directory before starting another observer.

## What the files mean

| File in the watch directory | Contents |
|---|---|
| `request.json` | Job and watch IDs, paths, manifest hash, timing options and optional comparison hashes |
| `state.json` | Observer process ID, phase, poll count, last worker state and final report hashes |
| `observer.log` | Output from the detached observer, often empty |
| `final.md` and `final.json` | The same review in human-readable and machine-readable form |

`watch-status` checks the saved reports against `state.json`. Use `audit` to check the current job files again.

- During `waiting` and `verifying`, `review_required` is usually `null`. The separate `worker_review_required` field can change as diagnostics arrive.
- At `complete`, read `status` for the primary result. Check `review_required` and `alerts` even if the result passed.
- At `timed_out`, the result is `unknown`. The observer stops waiting and leaves the solver alone. If the job finishes later, run `audit`.

Exit code 0 can mean the observer is running or the primary check passed. Codes 1, 2, 3 and 4 indicate failure or interruption, invalid input, unchecked results and uncertainty, respectively.

## Comparing two sets of results

Pass `--comparison OTHER_EVIDENCE` to `watch` or `audit`, or use `comparison=...` in Python. The directory should contain the same step folders as the original. The observer saves file hashes when it attaches and checks them again during verification.

The Markdown report shows both results. In JSON, check `status_scope`, `status` and `comparison_status`. The command’s exit code follows the primary job. A comparison can fail its reference check even when both solutions converge.

For HFSS, `verification.variation_labels` and `comparison.variation_labels` preserve the eigenmode header labels. The reader distinguishes blank, missing, ambiguous and unavailable labels. `different_variation_labels` lists steps where two recorded labels differ. Confirm the model and variation before interpreting a mismatch.

## Recovery limits

The observer checks ownership, events and heartbeat gaps, including the first and last intervals. Adaptive pass records are separate from heartbeats. Large gaps or inconsistent UTC timestamps prompt a review. A valid final report takes precedence over an old heartbeat. An execution failure remains a failure even if usable exports survive.

A local lock prevents concurrent observers from attaching to the same job path when they share a temporary directory. Use the same account and local filesystem. Other containers or hosts may have separate lock directories. Leave lock files in place. The operating system releases the lock when the observer exits.

If an observer disappears, confirm that it stopped and keep the original records. Attach a new observer to the same job in a fresh review directory. A stopped worker cannot automatically reclaim a running solver.

The audit checks hashes for seven worker records and three reports when available. It lists how many hashes it checked. For older jobs without report hashes, use `verify` on the exports and note the missing history.

## Optional session review

The watchdog works with all chat clients closed. A separate [listener](wakeup.md) can request one review in a designated session. Use `wake-check` to preview a request and [`wake-status`](wakeup.md#check-a-saved-review) to check a saved receipt. A review doesn’t authorize another solve.
