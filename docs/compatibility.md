# Compatibility

Choose a workflow and check the versions it needs. The base package requires Python 3.10 or later. [Offline checks](validation.md#reproduce-the-offline-checks) run on Windows and Ubuntu without AEDT or an agent client.

## Ansys Electronics Desktop

| AEDT release | Coverage in AEDT Bridge |
|---|---|
| Before 2022 R1 | Untested. Outside the [documented PyAEDT range](https://aedt.docs.pyansys.com/version/stable/Getting_started/Installation.html). |
| [2022 R1](#aedt-2022-r1-on-windows) | Windows HFSS saved exports only. Standard headless startup failed on 2022.1.2. |
| 2022 R2 through 2025 R2 | Untested. |
| **2026 R1** | Windows HFSS eigenmode jobs through [PyAEDT](../skills/aedt-bridge/references/scripts.md#cavity-test) and [native batch](usage.md#use-your-own-model). |
| 2026 R2 | Untested. |

The [live HFSS example](validation.md#supervised-pyaedt-cavity-test) uses Python 3.12, [PyAEDT 1.12.0](https://pypi.org/project/pyaedt/1.12.0/) and psutil. The native batch path requires an installed AEDT executable. Live Linux AEDT and live Q3D extraction remain unverified.

### AEDT 2022 R1 on Windows

Use `verify` with [existing exports](usage.md#quickstart). AEDT Bridge 0.6.0rc2 can read saved HFSS eigenmode results from 2022.1.2. The standard PyAEDT example and native preparation command both fail during headless startup on that build. Use 2026 R1 for live jobs.

## Codex and DeepSeek Harness

These versions apply to the [optional review listener](wakeup.md#host-contract). Job submission, monitoring and verification work without a client.

| Windows interface | Tested build | Integration |
|---|---|---|
| Codex App Server | [0.180.0-alpha.5.1](https://github.com/openai/codex/releases/tag/rust-v0.180.0-alpha.5.1) | Resume a dedicated thread or connect through its owning App Server. |
| DeepSeek Harness (DSH) headless | [0.4.0-rc.1](https://github.com/deepseek-ai/deepseek-harness/blob/dsh-v0.4.0-rc.1/packages/bundle/headless/README.md) | Resume a session with its original profile and workspace. |
| DSH Desktop | [0.4.0-rc.1](https://github.com/deepseek-ai/deepseek-harness/blob/dsh-v0.4.0-rc.1/packages/api/session-controller/src/index.ts) | Requires a host-provided Session Controller adapter. No desktop extension is included. |

### What changes between client versions?

The minimum compatible client versions are unknown. Check the interfaces below before using a different build.

- **Codex** needs `thread/turns/list` to check the preceding turn and `ordinaryUsageAllowed` to check capacity. The field appears in [0.154.0](https://github.com/openai/codex/blob/rust-v0.154.0/codex-rs/app-server-protocol/schema/typescript/v2/GetAccountRateLimitsResponse.ts). The [0.180.0 tool output schema](https://github.com/openai/codex/blob/rust-v0.180.0/codex-rs/app-server-protocol/schema/typescript/v2/TurnToolOutput.ts) includes `kind` and `retain`.
- **DSH headless** needs `--session-id`, `--permission-mode` and `--json`. The [0.2.1-rc.5 CLI](https://github.com/deepseek-ai/deepseek-harness/blob/dsh-v0.2.1-rc.5/packages/bundle/headless/src/index.ts) lacks `--permission-mode`. The [0.2.2-rc.1 CLI](https://github.com/deepseek-ai/deepseek-harness/blob/dsh-v0.2.2-rc.1/packages/bundle/headless/src/index.ts) includes all three flags.

## Check your installation

Run the commands for the components you use. They do not launch a simulation or request a model response.

```sh
python --version
aedt-bridge doctor
codex --version
dsh --version
dsh --profile headless --help
```

`doctor` lists executables and Python packages. Check license availability separately. For a live job, use `BRIDGE_AEDT_VERSION` with the cavity script or `--exe` with a native job.

Before unattended use, [check session continuity](wakeup.md#check-session-continuity) in a dedicated session. When filing a [compatibility report](../.github/ISSUE_TEMPLATE/compatibility_report.md), include the versions, workflow and outcome. Omit local paths, IDs, raw command output and transcripts.
