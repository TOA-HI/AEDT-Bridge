# Agent reviews after a job finishes

If a solver runs longer than an agent session, a separate Python listener can ask the original Codex or DeepSeek Harness (DSH) session to review the result. The listener follows an existing [watchdog](watchdog.md) and can request one read-only review.

[Two-turn example](#two-turns-in-the-same-conversation) · [Compatibility](compatibility.md#codex-and-deepseek-harness) · [Preview](#preview-without-a-model) · [Saved reviews](#check-a-saved-review) · [Host setup](#host-contract)

The worker and watchdog run independently of the listener. They keep writing local reports even when all clients are closed. The host application starts the listener and handles any restart. Installing AEDT Bridge leaves desktop apps and scheduled tasks unchanged.

```mermaid
flowchart TB
    accTitle: Watchdog delivery to a single authorized session
    accDescr: The listener compares a completed watchdog report with a fresh audit, checks permission and waits for capacity, then reserves the request before sending. If the outcome is unclear it preserves the reservation and checks history when available.
    W["Watchdog finishes"]:::run --> V["Check audit<br/>and consent"]:::data
    V -->|Valid| P["Check session<br/>and capacity"]:::data
    V -->|Invalid| H(["Hold"]):::stop
    P -->|Busy or limited| D["Wait"]:::keep
    D -.-> P
    P -->|Ready| L["Reserve once<br/>and send"]:::run
    L -->|Confirmed| R(["Record reply"]):::done
    L -->|Uncertain| Q["Keep receipt<br/>Check history"]:::fix
    classDef run fill:#075E62,stroke:#40A1A1,color:#fff
    classDef data fill:#E3F0FF,stroke:#3675BF,color:#144E8B
    classDef keep fill:#EFF4FB,stroke:#6784A5,color:#183955
    classDef done fill:#E0F6EA,stroke:#23875A,color:#0B5437
    classDef stop fill:#FDE9EC,stroke:#CD4E66,color:#8B1831
    classDef fix fill:#FFF2CF,stroke:#BB780B,color:#6F4200
    linkStyle 2 stroke:#CD4E66,stroke-width:2px
    linkStyle 3,4 stroke:#3675BF,stroke-width:2px
    linkStyle 6 stroke:#23875A,stroke-width:2px
    linkStyle 7 stroke:#BB780B,stroke-width:2px
```

## Two turns in the same conversation

A listener can resume a completed exchange after the submitting client exits. The host keeps the session binding and runs the listener separately. This example shows how a warning reaches the same conversation.

| Stage | Example |
|---|---|
| User | “Check the saved job when it finishes. Flag any warnings before the next solve.” |
| Agent | “The job is running. The watchdog will check the result.” |
| Listener | The watchdog finishes and the listener sends a read-only review request to the original session. |
| Agent | `INSPECT` — “The result passed the configured checks. Review the mesh warning before proceeding.” |

The request contains a summary. The reply does not start a solve or change the model.

### Where to look for the reply

- **Codex** records the notice as a tool result and the answer as a new turn in the designated thread. Check that thread through its owning App Server.
- **DSH headless** returns the answer in the resumed session’s final JSON event. A separate Desktop window may use a different profile. Desktop integration requires a [Session Controller adapter](#dsh).
- **The bridge** stores delivery status and the action in a private ledger. `wake-status` reads that receipt. For the full reply, use the original client history.

Closing a client after a completed turn allows an exclusive handoff. Selecting **Stop** cancels the turn and blocks automatic delivery. If the listener exits too, another authorized process must pick up the saved state. See [tested client versions](compatibility.md#codex-and-deepseek-harness).

### Check session continuity

Use a dedicated session and a [short offline replay](watchdog.md#quick-check). With the [host listener](#host-contract) running, let the first client exit after a completed turn. After delivery, confirm that the follow-up appears in the same session and that [`wake-status`](#check-a-saved-review) shows a matching receipt. The replay requires no solver license. The review can incur a model charge.

## Preview without a model

Use the job and watch IDs from the `submit` and `watch` receipts. If the observer compared two sets of exports, include the original `--comparison` directory.

```sh
aedt-bridge wake-check jobs/example --watch reviews/example --job-id JOB_ID --watch-id WATCH_ID
```

| Exit | Status | Meaning |
|---|---|---|
| 0 | `ready` | The watchdog report agrees with a fresh audit. Check `event.result` for the job outcome. |
| 3 | `waiting` | The observer is waiting for the worker or checking the result. |
| 4 | `held` | The job identity, observer or saved results need attention. Check `reason`. |

A verified failure is a valid result for review. The listener asks the agent to return `DIAGNOSE` for a failed or interrupted job, `INSPECT` for warnings or unchecked results, and `REPORT` for a clean pass. A missing completion marker, observer timeout or damaged report puts the request on hold. See [watchdog recovery](watchdog.md#recovery-limits).

## Check a saved review

After a disconnect, use `wake-status` with the original IDs and the listener’s SQLite ledger. Set `--platform` to `codex` or `dsh`. Include the same `--comparison` directory if you used one.

```sh
aedt-bridge wake-status jobs/example --watch reviews/example --job-id JOB_ID --watch-id WATCH_ID --platform codex --ledger private/reviews.sqlite3
```

The Python equivalent is `wake_status(ref, platform="codex", ledger=ledger)` from `aedt_bridge.wakeup`. Both interfaces check the evidence again and read the receipt locally. Neither requires credentials or contacts a client.

| Exit | Status | Next step |
|---|---|---|
| 0 | `completed` | Read the reply in the original conversation. Check `job_status`, `action`, `review_required` and `alerts`. |
| 1 | `rejected` | Check why the provider or client refused the request. |
| 3 | `waiting` | Check the worker and observer. |
| 3 | `deferred` | Wait until `check_after`, expressed in UTC epoch seconds. When `check_due` is true, the authorized owner can check capacity again. |
| 3 | `accepted` | The host queued the request. Look for a final reply in history. |
| 4 | `uncertain` or `unconfirmed` | Keep the reservation and inspect the original conversation. |
| 4 | `held` | Check `reason` and the original files before taking further action. |

For example, `status=completed`, `job_status=failed` and `action=DIAGNOSE` mean the agent replied about a failed simulation. A reply grants no permission to rerun the solver.

Receipts identify a job and platform within one ledger. They cannot tell you which conversation to use or whether the listener is still running. A missing receipt may mean you selected the wrong file. Use the original ledger in its default SQLite format. If it is unavailable or uses an unsupported journal mode such as WAL, the reader returns `held`.

## Host contract

The host application controls the account, workspace and session. Before requesting a review, confirm that the user approved the provider, conversation and cost. Only one process should own the session. Check for cancellation, pending approvals, retries or another active client.

Keep the receipts and ledger in a private directory outside the source tree, job, review and exports. The listener needs three inputs from the host.

- `WatchRef` contains the job and review directories, both original IDs and any comparison directory.
- `Permit` names the platform, session, absolute workspace path and expiry in UTC epoch seconds. Both authorization flags default to false.
- A connector communicates with the selected client. The host can supply an `authorize` callback to check for cancellation during a wait.

The examples below use two host functions. `allowed()` checks local permission without calling a model. `route_check(permit)` returns `Readiness("idle")` for an authorized, available DSH session, `Readiness("busy")` for active work, `Readiness("unavailable", retry_at)` for a temporary limit or `Readiness("blocked")` when a person needs to intervene.

```python
from aedt_bridge.wakeup import (
    Codex, DshHeadless, Permit, WatchRef, codex_stdio, reconcile, wake,
)


def pin_job(job_dir, review_dir, submitted, watched, comparison=None):
    if submitted["job_id"] != watched["job_id"]:
        raise ValueError("Mismatched receipts")
    return WatchRef(job_dir, review_dir, submitted["job_id"], watched["watch_id"], comparison)


def follow_codex(ref, ledger, executable, workspace, thread_id, prior_turn_id,
                 limit_id, expires_at, allowed):
    permit = Permit("codex", thread_id, workspace, expires_at,
                    exclusive=True, allow_one_review=True)
    with codex_stdio(executable, workspace) as call:
        client = Codex(call, prior_turn_id=prior_turn_id, limit_id=limit_id)
        return wake(ref, permit=permit, connector=client, ledger=ledger,
                    wait_s=21600, poll_s=30, authorize=allowed)


def follow_dsh(ref, ledger, executable, workspace, opening, final, expires_at,
               route_check, allowed, use_saved_sign_in=False):
    permit = Permit("dsh", opening["sessionId"], workspace, expires_at,
                    exclusive=True, allow_one_review=True)
    client = DshHeadless(executable, session=opening, final=final, check=route_check,
                         use_saved_sign_in=use_saved_sign_in)
    return wake(ref, permit=permit, connector=client, ledger=ledger,
                wait_s=21600, poll_s=30, authorize=allowed)
```

Use an absolute path to a trusted executable. Run the listener in a process that can outlive the submitting terminal. `wait_s=0` checks once. Positive values allow up to seven days of local waiting. Authorization, client I/O and solver execution each have separate deadlines.

During a capacity delay, `poll_s` sets the interval for local cancellation checks. The next audit and client check wait until the saved deadline. If permission would expire first, the listener saves the delay and returns `held`. Renewing permission preserves the deadline.

### Codex App Server

Pass the [owning App Server’s](https://learn.chatgpt.com/docs/app-server) initialized `call(method, params)` to `Codex`. Use `codex_stdio` only for a dedicated local thread after the previous process exits and hands over ownership. A second server can report `notLoaded` for an active conversation, so avoid attaching it to an open desktop thread.

Supply the last turn ID and the approved usage bucket. The previous turn must have completed or ended with `usageLimitExceeded`. A different last turn, an explicit stop or an unknown error blocks delivery. The connector sends the notice through `turn/start` and checks for the matching turn and reply.

When multiple usage windows are exhausted, the listener checks again 60 seconds after the latest reset. Without an estimate, it allows up to three hourly rechecks. The client must confirm available capacity before a request can proceed. Account restrictions and pending approvals still apply.

### DSH

For a [headless session](https://github.com/deepseek-ai/deepseek-harness/blob/dsh-v0.4.0-rc.1/packages/bundle/headless/README.md), wait for the first CLI exchange to finish and the process to exit. Keep the same profile. Save these fields from `--json` output.

| Record | Fields |
|---|---|
| Opening | `type`, `sessionId`, `cwd` |
| Final | `type`, `sessionId`, `reason.kind` |

The connector resumes the exact session ID, requests read-only permissions and sends the notice on standard input. If it cannot resume that session, it stops.

Use the same sign-in method throughout. The default uses the headless profile. To use an explicitly approved saved sign-in, enter the `headless_command(executable, use_saved_sign_in=True)` context manager for the first invocation and pass the same option to `DshHeadless`. DSH manages its credentials. The bridge keeps them out of the ledger.

For an application that owns a [Session Controller](https://github.com/deepseek-ai/deepseek-harness/blob/dsh-v0.4.0-rc.1/packages/api/session-controller/src/index.ts), use `DshSession(check=route_check, prompt=prompt, events=events)`. The application implements each callback and sets its deadline. Each callback takes one request and returns the resolved controller response.

`prompt` receives the session ID, stable request ID, queue mode and text. `events` reads a page of history for the same session. After a final event, call `reconcile` to check the reply. The package includes no desktop extension.

## Recovery and privacy

Use one persistent local `.sqlite3` ledger per installation or workspace. The listener reserves each job and platform before it sends a request. Attaching a new observer leaves the reservation in place. Replacing the file or running separate ledgers can allow duplicate requests.

If `wake` returns `waiting`, `busy` or `deferred`, this attempt sent no prompt. For `held`, check the authorization, client state, saved evidence and storage. A timeout during delivery can leave a request in progress.

For `accepted` or `uncertain`, the owner can call `reconcile(ref, permit=permit, connector=client, ledger=ledger, authorize=allowed)`. It checks Codex or DSH controller history without starting another turn. Headless DSH requires a manual history check if the response is lost. A crash between reservation and transmission may leave a reservation even if no prompt reached the model.

A `completed` receipt confirms the expected marker, action and second line. Read the advice in the original client and check it against the simulation. Investigate `unconfirmed` or `rejected` results there as well.

The notice includes an opaque ID, source category, outcome, comparison, review flag and selected alerts. It omits paths, objectives, raw errors, design details and numerical exports. A client may still send earlier conversation and workspace context to its provider. Use a dedicated session and review the [security policy](../SECURITY.md).
