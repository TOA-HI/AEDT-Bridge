# Working on AEDT Bridge

Read [CONTRIBUTING.md](CONTRIBUTING.md) and the relevant guide before editing. Use Python 3.10 or later for the base package.

- Use synthetic inputs for offline tests. Keep generic test code and templates small. Generate files under a temporary directory and leave the checkout clean.
- Keep public documentation focused on installation, interfaces, behavior and limitations. Omit local measurements, run histories, conversation excerpts and machine details.
- Keep project files, exported results, credentials and logs outside the repository. Never use a real project as a test fixture.
- Run `python -m unittest discover -s tests -v` and check relevant examples. For package changes, follow the distribution checks in the contributor guide.
- Stage only intended paths. Review the complete outgoing history, run `python tools/check_source.py` and resolve any push guard failures at their source. In a managed checkout, verify the installed pre-push hook with the workspace instructions and confirm it runs during `git push --dry-run`. Never disable hooks or force a push to bypass a check.

A successful offline test does not authorize a licensed solve, an agent request or publication. Use the [operator skill](skills/aedt-bridge/SKILL.md) for jobs on a solver host.
