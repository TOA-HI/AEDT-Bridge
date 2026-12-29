# Job and evidence formats

A job file resolves its project path relative to the JSON file. Output paths are relative to the caller’s working directory. For an inventory, the minimal job is `{"version":1,"project":"Model.aedt","steps":[]}`.

## Example job

```json
{
  "version": 1,
  "project": "Model.aedt",
  "timeout_s": 3600,
  "variables": {"Design1": {"gap": "20um"}},
  "steps": [
    {"id":"sweep","design":"Design1","setup":"Setup1","adapter":"report_csv",
     "options":{"report":"Response","numeric_columns":["Frequency [GHz]","Gain [dB]"],"min_rows":5}}
  ]
}
```

Replace the example names with the ones returned by `inspect`. Variables must already exist in the design. Inspection ignores proposed changes. Omit variables and edits when extracting a saved solution.

Give each step a unique, portable lowercase ID. List its prerequisites in `after`. Native steps run serially on the same working copy.

## Adapters

`verify JOB EVIDENCE` reads one directory per step under `EVIDENCE/ID`.

| Adapter | Options | Expected files and checks |
|---|---|---|
| `generic` (default) | None | No numerical checks. Exit code 3. |
| `report_csv` | `report`, `numeric_columns` and optional `min_rows` | `report.csv` with exact headers and finite values in the selected columns |
| `hfss_eigenmode` | `modes`, `max_delta_pct`, `consecutive` and optional `min_passes`, `mesh_from`, `reference_ghz` and `max_error_pct` | `native.eig`, `native.csv`, `convergence.EMConvData` and, for a mesh link, `mesh.profile` |
| `q3d_capacitance` | `frequency_hz`, `net_count` and optional `nets` and `symmetry_atol_ff` | `matrix.csv` containing the original Maxwell capacitance matrix in fF |

## HFSS results

`frequencies_ghz` and `absolute_error_pct` follow mode order. `final_deltas_pct` follows **adaptive pass order**. Each entry is the largest relative frequency change across modes for one pass, in percent. Use `PassNo` and `MaxDeltaFreq` in the convergence file to match each entry to its pass.

Use positive integers for counts and express percentage changes in percent units. Set `reference_ghz` and `max_error_pct` together. For a mesh link, include the source step ID in both `after` and `options.mesh_from`. The latter checks for a same-design `LastAdaptive` mesh import. Step options describe the expected results. Use [edits](edits.md) to change the model.

## Saved evidence

A replay checks the files currently present. Compare hashes with a trusted earlier manifest when the source matters. The files alone cannot establish which project produced them. Projects with external CAD files, libraries or mesh links may require separate staging.
