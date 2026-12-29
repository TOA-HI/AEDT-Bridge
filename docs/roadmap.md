# Roadmap

The main goal is reliable recovery after a long AEDT run. Someone opening a new terminal should be able to find the original job, see what finished and decide whether the results are usable.

## Available today

- A local worker runs a [PyAEDT script](../skills/aedt-bridge/references/scripts.md), a native batch job or an offline replay. It saves the inputs, progress, logs and results.
- A [watchdog](watchdog.md) can verify the results after the submitting session closes. A later session can also run the checks directly with `audit`.
- An optional [review connector](wakeup.md) can request a single follow-up in an existing Codex or DeepSeek Harness session. `wake-status` reads the saved receipt after a disconnect.

See the [installation checks](validation.md) to verify a workflow and the [architecture guide](../DESIGN.md) for details of how the worker, observer and agent interact.

## Next priorities

### Recovery after an interruption

A lost terminal, a stopped worker and a solver timeout can look alike from a new session. The next step is to make those cases easier to distinguish in the command output. Useful details include the last confirmed owner, the last sign of solver activity and any exports that can still be checked.

Regression cases include a lost launch receipt, an interrupted report write, a clock change and a solver that stays quiet for several passes. A fresh reader should reach the same conclusion each time without changing the job or starting AEDT.

### Longer runs and more platforms

| Test | What to check |
|---|---|
| Multi-hour live solve | Solver launch count, heartbeat gaps, adaptive passes, final diagnostics and an independent read of the exports |
| Native Linux AEDT | Executable discovery, process lifetime after shell exit, file formats and agreement with the Windows reference case |
| Live Q3D extraction | Net order, matrix units, symmetry and agreement with the original AEDT export |
| Host restart | Identification of unfinished work, surviving files and any uncertainty about ownership |

The current worker cannot take over an existing solver process after a restart. If a result is incomplete, keep the original files and follow the [recovery guide](../skills/aedt-bridge/references/recovery.md).

### Agent integrations

Further tests will cover client versions, permissions, account limits and recovery from a lost reply. The most useful case is a result that becomes available after the agent has reached a usage limit.

Optional progress summaries and a local MCP interface for job discovery and status are under consideration. The current package keeps routine updates on disk. It installs no desktop extension, scheduler or background service.

## Solver support

[PyAEDT](https://github.com/ansys/pyaedt) provides the modeling and solver APIs. New bridge adapters are most useful when several workflows need the same export and acceptance checks. Driven HFSS and Maxwell are candidates for future examples.

[Compatibility reports](../.github/ISSUE_TEMPLATE/compatibility_report.md) help identify which platforms, solver versions and workflows to test next.
