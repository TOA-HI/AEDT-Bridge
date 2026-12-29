---
name: Compatibility report
about: Share your experience with a particular platform or AEDT release
title: "[Compatibility] "
---

## Environment

- AEDT Bridge and Python versions
- Operating system and version
- AEDT release, solver mode and PyAEDT version, if applicable
- Client version and interface, such as Codex App Server, DSH headless or DSH Desktop
- Whether you used a configured model or a local responder for an agent review

## What did you try?

Name the example or describe the workflow. Was it an offline check, a replay, an export from a saved solution or a live solve?

## Results

What worked? Did you need any changes to the setup? Include relevant warnings and anything you couldn’t verify.

For background jobs, did the heartbeat continue after submission? Could a new session read the report?

For conversation recovery, did the first turn finish before the client closed? Did the reply appear in the same session? Please omit session IDs, receipts and chat transcripts.

Please use the bug report template for reproducible failures. Describe the connector behavior and omit solver measurements, project files, logs, screenshots and private system details.
