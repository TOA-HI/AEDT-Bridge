# HFSS preparation

Use `inspect` on the intended input before writing an `edits` list. Face IDs can change between models. Both `validate` and `solve` apply edits to a private copy. Inspection ignores edits and `extract` rejects them. A failed edit stops the job before the solve.

## Operations

### Replace a wall

`replace_wall` changes a named Perfect E wall to Perfect H or vice versa. Use it only for simple solid-face boundaries the user intends to replace. Supply the full face selection in `faces`, the observed type in `from` and the requested type in `to`.

The bridge checks the name, type and selection before replacing the wall, then verifies the new faces. Special options and external references are lost when the wall is recreated.

### Create an eigenmode setup

`create_eigenmode` adds a setup to an HFSS eigenmode design. The name must be unused. The setup uses real-frequency convergence with lambda and material refinement. Supply all the fields shown below and check the saved settings against the study.

## Example

The two entries illustrate independent edits. Replace the names, face IDs and settings with values from the intended model.

```json
[
  {"op":"replace_wall","design":"Device","name":"SymmetryPlane",
   "faces":[22,23],"from":"Perfect E","to":"Perfect H"},
  {"op":"create_eigenmode","design":"Device","name":"EigenScan",
   "min_ghz":2.5,"modes":3,"max_delta_pct":0.05,"min_passes":3,
   "max_passes":9,"consecutive":2,"refine_pct":20,"basis_order":1}
]
```

## Check the result

Record the reason for each edit and keep the original project. The job format accepts the operations supported by the installed package. Run custom code through the [script interface](scripts.md).

For an independently known spectrum, set both `reference_ghz` and `max_error_pct` in the step options. Supply one positive reference frequency per mode in the expected order. The percentage error is 100 times the absolute frequency difference divided by the reference frequency. Use this check only when the mode order is known. These options affect verification only.
