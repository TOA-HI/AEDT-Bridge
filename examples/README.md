# Examples

The offline examples generate synthetic inputs in a new directory. They require no AEDT installation. The live example creates a vacuum cavity from scratch.

## Offline examples

Install AEDT Bridge and run these commands from the repository root. Choose a fresh output directory when repeating the example.

```sh
python examples/make_demo.py scratch/example
aedt-bridge verify examples/offline.json scratch/example/evidence
aedt-bridge verify examples/q3d.json scratch/example/evidence
aedt-bridge plan examples/box_mesh.json
```

| Example | Expected result |
|---|---|
| [offline.json](offline.json) | Verify the HFSS, matrix and CSV exports. The HFSS reader skips trailing empty passes. |
| [q3d.json](q3d.json) | Align the columns with the row labels before checking matrix symmetry. |
| [box_mesh.json](box_mesh.json) | Confirm that the plan orders the source setup before the dependent setup. Both setups and the mesh link must exist in the project. |

## Live examples

[inspect.json](inspect.json) lists the designs and setups in an existing project. [report.json](report.json) checks a saved frequency response. Replace the example project and setup names with the ones in your [project inventory](../docs/usage.md#use-your-own-model).

The [PyAEDT script](pyaedt_cavity.py) creates a vacuum cavity. The [job file](cavity.json) defines the checks for its exports. See the [run instructions](../skills/aedt-bridge/references/scripts.md#cavity-test) and [verification steps](../docs/validation.md#supervised-pyaedt-cavity-test). This example requires AEDT and a solver license.

## Finding 30 eigenmodes overnight

A study needs 30 distinct eigenmodes. HFSS 2026 R1 allows [up to 20 modes per setup](https://ansyshelp.ansys.com/public/Views/Secured/Electronics/v261/en/Subsystems/HFSS/Content/HFSS/SettingtheNumberofModes.htm). The agent has permission to repeat an incomplete export once.

1. Request 20 modes. Check the result against the expected count, convergence criteria and warning policy.
2. If the export is incomplete, inspect the saved solution. If it contains the requested modes, run `extract` in a new directory and verify the new export. Otherwise, pause for review.
3. Choose the next [minimum frequency](https://ansyshelp.ansys.com/public/Views/Secured/Electronics/v261/en/Subsystems/HFSS/Content/HFSS/SettingtheMinimumFrequency.htm) using the accepted result and a trusted reference. Check for overlap or gaps before requesting the remaining 10 modes.
4. Confirm that the combined results cover the requested modes. If mode identity is uncertain, inspect field patterns or ask for review.

AEDT Bridge checks each export separately. The caller decides whether the combined results satisfy the study.

A [watchdog](../docs/watchdog.md) can verify the first solve while the agent is offline. A script or agent must [schedule the next solve](../DESIGN.md#job-events-and-scheduling). See [session handoff](../docs/usage.md#submit-and-continue-later) for a short offline example.
