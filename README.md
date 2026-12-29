# AEDT Bridge

AEDT Bridge runs and monitors headless Ansys Electronics Desktop (AEDT) simulations. Its Python API and command-line tools let scripts and AI agents submit jobs, check results and recover from interruptions.

[Quickstart](docs/usage.md#quickstart) · [Compatibility](docs/compatibility.md) · [Examples](examples/README.md) · [Agent skill](skills/aedt-bridge/SKILL.md) · [Architecture](DESIGN.md#job-events-and-scheduling) · [Validation](docs/validation.md)

## Overnight HFSS example

An overnight study needs 30 eigenmodes. HFSS 2026 R1 allows [up to 20 modes per setup](https://ansyshelp.ansys.com/public/Views/Secured/Electronics/v261/en/Subsystems/HFSS/Content/HFSS/SettingtheNumberofModes.htm), so a script or agent must plan at least two solves.

After the first solve, the agent checks the exported mode count, convergence and warnings. If the saved solution is complete but the export is missing a row, the agent can repeat the export without solving again. Once the first 20 modes are accounted for, it can [plan the remaining 10](examples/README.md#finding-30-eigenmodes-overnight) and check for gaps or duplicates.

## Long-running jobs

`submit` starts a worker that saves progress, solver messages and results on the solver host. The job can outlive the submitting session if the host stays awake and allows background processes.

```mermaid
flowchart TB
    accTitle: Long-running AEDT jobs across agent sessions
    accDescr: A worker runs AEDT independently and saves its results. An agent can open the report later. An optional watchdog can verify it and a separate listener can request one review in the approved session.
    A(["Agent submits once"]):::person --> W["Worker runs AEDT<br/>and saves progress"]:::run
    W --> R[("Saved report")]:::data
    W -.-> V["Watchdog<br/>checks results"]:::keep
    R -->|Read later| U(["Agent reviews the result"]):::person
    V -.->|Wake via listener| U
    classDef person fill:#F1EAFF,stroke:#8964C2,color:#512087
    classDef run fill:#075E62,stroke:#40A1A1,color:#fff
    classDef data fill:#E3F0FF,stroke:#3675BF,color:#144E8B
    classDef keep fill:#EFF4FB,stroke:#6784A5,color:#183955
    linkStyle 0 stroke:#289990,stroke-width:2px
    linkStyle 1,3 stroke:#3675BF,stroke-width:2px
    linkStyle 2,4 stroke:#8964C2,stroke-width:2px
```

A new session can find the job with `list`, check `status` and read the `report`. An optional [watchdog](docs/watchdog.md) rechecks the results independently when the worker finishes.

<a name="automatic-conversation-recovery-in-codex"></a>

### Conversation recovery in Codex and DSH

The host can start a separate [Python listener](docs/wakeup.md#host-contract) to request one read-only review in the original conversation. The listener can outlive the terminal. Running `watch` alone saves the report. An explicit **Stop** blocks the follow-up.

When the job finishes, the listener checks the watchdog report, the session and the client’s available capacity. If the account is temporarily limited, it waits before checking again. A saved receipt helps prevent duplicate requests.

<details>
<summary>Example of a review after the submitting client closes</summary>

```text
worker    status=passed  review_required=true
watch     phase=complete
listener  action=INSPECT  delivery=completed
```

The checks passed, but a warning still needs review. The agent’s reply appears in the [original conversation](docs/wakeup.md#two-turns-in-the-same-conversation). Use [`wake-check`](docs/wakeup.md#preview-without-a-model) to preview a request or [`wake-status`](docs/wakeup.md#check-a-saved-review) to read its receipt. Neither command contacts a model.

</details>

## The simulation feedback loop

[PyAEDT](https://github.com/ansys/pyaedt) handles modeling and solver settings. AEDT Bridge supervises a PyAEDT script or runs named setups in batch mode. It checks HFSS eigenmode results, Q3D capacitance matrices and saved CSV reports.

```mermaid
flowchart TB
    accTitle: The simulation feedback loop
    accDescr: A script or AI agent submits a job to AEDT Bridge. The worker runs Ansys AEDT through PyAEDT or batch mode, checks the exports and returns a report. The caller decides what to do next.
    C(["Script or AI agent"]):::person -->|Submit job| B["AEDT Bridge"]:::run
    B <-->|PyAEDT or batch| E["Ansys AEDT"]:::keep
    B -->|Check exports| R[("Report and<br/>warnings")]:::data
    R -->|Choose<br/>next step| C
    classDef person fill:#F1EAFF,stroke:#8964C2,color:#512087
    classDef run fill:#075E62,stroke:#40A1A1,color:#fff
    classDef data fill:#E3F0FF,stroke:#3675BF,color:#144E8B
    classDef keep fill:#EFF4FB,stroke:#6784A5,color:#183955
    linkStyle 0 stroke:#3675BF,stroke-width:2px
    linkStyle 1,2 stroke:#289990,stroke-width:2px
    linkStyle 3 stroke:#8964C2,stroke-width:2px
```

A script can follow fixed rules. An agent can use the same report to investigate a warning, correct a setup or choose the next simulation within the study’s budget.

## Fault recovery

Read `review_required` and `alerts` alongside the job status. A solver can converge with an unintended boundary condition. A [reference check](docs/validation.md#supervised-pyaedt-cavity-test) can flag the discrepancy before an agent starts the next job.

```mermaid
flowchart TB
    accTitle: How the agent handles a fault
    accDescr: The agent reviews the run. It can correct a known fault within budget and verify again. It pauses on uncertainty and proceeds only after acceptance.
    A["Check results<br/>and warnings"]:::person -->|Accepted| M(["Next job"]):::done
    A -->|Issue| H["Find cause"]:::data
    H -->|Unclear| P(["Pause"]):::stop
    H -->|Approved fix| F["Apply and<br/>recheck"]:::fix
    F --> A
    classDef person fill:#F1EAFF,stroke:#8964C2,color:#512087
    classDef data fill:#E3F0FF,stroke:#3675BF,color:#144E8B
    classDef done fill:#E0F6EA,stroke:#23875A,color:#0B5437
    classDef stop fill:#FDE9EC,stroke:#CD4E66,color:#8B1831
    classDef fix fill:#FFF2CF,stroke:#BB780B,color:#6F4200
    linkStyle 0 stroke:#23875A,stroke-width:2px
    linkStyle 2 stroke:#CD4E66,stroke-width:2px
    linkStyle 3 stroke:#BB780B,stroke-width:2px
    linkStyle 4 stroke:#289990,stroke-width:2px
```

- **Missing setup.** Use `inspect` to check the name, correct the job file and `validate` a copy.
- **Poor convergence.** Review the adaptive passes before changing the pass limit. Keep the original tolerance.
- **Lost connection.** Check the existing worker before retrying. The solver may still be running when heartbeats stop.

If the cause is unclear or the retry budget is exhausted, pause for review.

## Compatibility

| Workflow | Tested environment |
|---|---|
| Offline checks | Python 3.10 and 3.13 on Windows and Ubuntu |
| Live HFSS | AEDT 2026 R1 on Windows, with PyAEDT 1.12.0 on Python 3.12 or native batch mode |
| Saved HFSS exports | [AEDT 2022 R1 on Windows](docs/compatibility.md#aedt-2022-r1-on-windows) |
| Conversation recovery | Codex App Server 0.180.0-alpha.5.1 and DSH headless 0.4.0-rc.1 on Windows |

See the [version tables](docs/compatibility.md) for AEDT 2022 R1 through 2026 R2, older client APIs and the DSH Desktop test.

[Try a 30-second offline job](docs/usage.md#submit-and-continue-later) · [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md) · [MIT license](LICENSE)
