# Changelog

## Unreleased

- Generate synthetic exports with `python examples/make_demo.py scratch/demo` before running the [offline examples](examples/README.md). The package now includes the generator in place of exported files.

## 0.6.0rc2

Initial public preview of AEDT Bridge.

- Run named AEDT setups or supervise a PyAEDT script from Python or the command line.
- Follow long-running jobs from another session and recheck saved exports with the local watchdog.
- Check HFSS eigenfrequencies, Q3D capacitance matrices and CSV reports.
- Review convergence, mesh warnings and differences from reference values.
- Optionally request one review in an existing Codex or DeepSeek Harness session and check the saved receipt after a disconnect.

See the [quickstart](docs/usage.md#quickstart) and [installation checks](docs/validation.md) for examples and current limitations.
