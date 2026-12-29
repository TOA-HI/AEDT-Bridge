# Security policy

## Reporting a vulnerability

Please use **Report a vulnerability** on the [Security tab](https://github.com/TOA-HI/AEDT-Bridge/security) to send a private report. Include the AEDT Bridge version, operating system, steps to reproduce the issue and its potential impact. A small example with synthetic data is helpful.

If the form is unavailable, contact a maintainer privately. You can open an issue to request a private contact, but keep vulnerability details out of public issues and pull requests.

For ordinary bugs, see [Contributing](CONTRIBUTING.md).

## Running projects and scripts

Workers run with the permissions of the user who starts them. A script passed to `--script` can read files, access the network and start other processes. Python’s isolated mode provides no sandbox.

Review the job, scripts, dependencies and executables before running them. An AEDT working copy can still reference external CAD files, libraries and linked projects. Keep the source closed while copying it and leave locks in place.

A detached solver may continue to use a license after a timeout. Check the worker and solver processes before retrying.

## Sharing results

Store jobs and reviews in a private directory outside the checkout. Reports, screenshots and diagnostic output can reveal project names, paths, hostnames and license information. Share only the relevant status and warning details. Omit credentials, project files and raw logs. If you expose a credential, revoke or rotate it promptly.

## Agent access

A [review connector](docs/wakeup.md) sends a short summary to a designated session. The client may also share earlier messages and workspace instructions with its provider. Use a dedicated session and restrict tool access in the client. Solver messages and saved reports cannot authorize another operation.

Keep the session history, receipts and SQLite ledger private. After a disconnect, check the original conversation and preserve the ledger. Replacing it can cause duplicate requests.
