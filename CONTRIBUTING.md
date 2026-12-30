# Contributing to AEDT Bridge

We welcome bug reports, fixes, documentation changes and feedback from other AEDT installations. You can run the test suite without Ansys or a solver license.

## Opening an issue

Check [existing issues](https://github.com/TOA-HI/AEDT-Bridge/issues) for a similar report. For suspected vulnerabilities, please follow the [security policy](SECURITY.md#reporting-a-vulnerability).

- Use the [bug report](.github/ISSUE_TEMPLATE/bug_report.md) for errors, unexpected results or missing warnings. Include the steps to reproduce the problem, what you expected and what happened.
- Use the [compatibility report](.github/ISSUE_TEMPLATE/compatibility_report.md) to share what worked on a particular operating system, AEDT release or client.

Use [synthetic data](examples/README.md) to illustrate a problem. Describe the command, expected behavior and actual status. Keep solver measurements, run histories and session transcripts private. For a background job, it helps to know whether the heartbeat continued after the terminal closed. There’s no need to repeat a licensed solve to file an issue.

## Development setup

Clone the repository and [activate a virtual environment](docs/usage.md#quickstart) with Python 3.10 or later. Run these commands from the repository root.

```sh
python -m pip install -e .
python -m unittest discover -s tests -v
python examples/make_demo.py scratch/check
python -m aedt_bridge verify examples/offline.json scratch/check/evidence
```

## Pull requests

Keep each pull request focused on one change. Explain how to reproduce the original issue, link any related issues and describe how you tested the change.

- For bug fixes, include a regression test when possible. Keep offline tests independent of AEDT and external services.
- For changes to the CLI or job format, update the affected examples and documentation.
- For a new adapter, follow the [design guide](DESIGN.md#extend-a-saved-report-without-changing-the-runner). Update the registry and schema, document the expected units and test both valid and invalid exports.

Say whether you used live data, a replay or a mock. For live tests, use a disposable project you have permission to run and include the AEDT release and solver mode.

## Before pushing

Run `python tools/check_source.py` after staging the intended files. The check reads the Git index and reports entry numbers without printing sensitive content. Use `git ls-files` to locate an entry. Review `git diff --cached`, the outgoing commits and your Git identity.

Generic tests and templates are welcome. Small, synthetic JSON inputs can go in `tests/fixtures/`. Create mock solver exports in a temporary directory. Keep solver files, local configuration, transcripts, measured results and test reports out of the repository. Run a secret scanner on the outgoing changes. A file deleted in a later commit can still be present in the history you push.

<details>
<summary>Testing the distribution</summary>

For packaging changes, start with a clean checkout and a fresh virtual environment. The following commands build the wheel from the source distribution and test the installed package.

```sh
python -m pip install build
python -m build
python -m pip install --no-index --no-deps --find-links dist --only-binary=:all: --pre aedt-bridge
python tools/check_distribution.py
python -m unittest discover -s tests -v
aedt-bridge --help
```

The [CI workflow](.github/workflows/offline.yml) runs these checks on Windows and Ubuntu. The distribution test checks the packaged examples, schema and agent skill. If you add an example or skill reference, list it in `pyproject.toml` so it ships in the wheel.

</details>
