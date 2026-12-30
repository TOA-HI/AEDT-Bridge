# Verifying an installation

Start with the offline examples to check the CLI and result readers. Then test the live workflow you plan to use. See [compatibility](compatibility.md) for supported environments and known limitations.

## Reproduce the offline checks

From a checkout with AEDT Bridge installed, run the following commands. The examples generate synthetic inputs in a new directory. They require no solver license or model provider.

```sh
python -m unittest discover -s tests -v
python examples/make_demo.py scratch/verify
aedt-bridge verify examples/offline.json scratch/verify/evidence
aedt-bridge verify examples/q3d.json scratch/verify/evidence
aedt-bridge plan examples/box_mesh.json
```

Both `verify` commands should return `passed`. Check that the plan lists the source setup before its dependent setup. The [CI workflow](../.github/workflows/offline.yml) runs these offline checks on Windows and Ubuntu.

## Supervised PyAEDT cavity test

The [cavity example](../skills/aedt-bridge/references/scripts.md#cavity-test) requires a licensed HFSS installation. It starts a headless session, creates a project and writes the exports for the [job definition](../examples/cavity.json).

1. Check the submission receipt and confirm that the worker owns the job.
2. Use `status` to follow progress. After completion, read `report` and check each step, `review_required` and `alerts`.
3. Run `audit` against the original job directory. Use `verify` to check the saved exports separately.

A completed process can leave missing exports or unresolved warnings. The bridge checks the criteria in the job file. The caller decides whether those criteria are adequate for the study.

## Native batch jobs

For an existing project, [inspect and validate a copy](usage.md#use-your-own-model) before solving. Confirm that the design, setup and variation match the job file. If the solution is already available, use `extract` to read it without starting another solve.

## Recovery checks

Use a [short offline replay](watchdog.md#quick-check) to check that the worker and observer can outlive the submitting shell. From a new session, find the existing job with `list`, confirm its identity and read `watch-status`. Follow the [recovery guide](watchdog.md#recovery-limits) if ownership or completion is unclear.

For an optional agent review, preview the event with [`wake-check`](wakeup.md#preview-without-a-model). After delivery, use [`wake-status`](wakeup.md#check-a-saved-review) to inspect the existing receipt. Confirm the reply in the [original conversation](wakeup.md#two-turns-in-the-same-conversation).

## Limits

Offline replays exercise monitoring and verification without running AEDT. They cannot establish solver reliability during a long live job. Client capacity checks use simulated limits in the offline suite. A host restart can interrupt a job, and the bridge cannot automatically reclaim a running solver.
