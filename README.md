# Action Log Monitor

Summarise a growing log in a separate, live GitHub Actions step. The producer
and watcher run in the same job and need access to the same files. The action
uses Bash and Python 3 on Linux runners, including GitHub-hosted Ubuntu.

## Quick start

Insert the watcher immediately before your long-running **step**. Keep your
existing build command or action in that step. Put the cancellation step after
it and point `cancel` at the watcher's `id`. Replace `OWNER/action-log-monitor@v1`
with the action repository and published ref you use.

```yaml
- name: Live build progress
  id: build_progress
  uses: OWNER/action-log-monitor@v1
  background: true
  continue-on-error: true
  with:
    log: build/output.log

- name: Build
  run: ./build.sh

- name: Stop Action Log Monitor
  cancel: build_progress
```

Open **Live build progress** in the job log for summaries. The build step
still has its own output. With `continue-on-error: true`, watcher errors
do not fail the build.

## Inputs

| Input | Default | Behaviour |
| --- | --- | --- |
| `log` or `log-finder` | Required | Specify exactly one primary log source. |
| `warning-log` or `warning-log-finder` | Omitted | Optionally track a separate warning file. |
| `error-log` or `error-log-finder` | Omitted | Optionally track a separate error file. |
| `trigger-seconds` | `120` | Normal heartbeat interval in seconds. Minimum 1. |
| `trigger-lines` | `120` | Report early after this many new primary lines. Use `0` for fixed cadence. |
| `snapshot-lines` | `10` | Maximum primary excerpt lines. Use `0` for counts and rates only. |
| `diagnostic-snapshot-lines` | Same as `snapshot-lines` | Per-file excerpt limit for warnings and errors. Use `0` to keep their counts and rates only. |
| `show-line-numbers` | `true` | Prefix each excerpt with its source line number. |
| `finder-timeout-seconds` | `0` | Wait this many seconds for each configured file, measured from watcher start. Zero waits indefinitely. Each finder invocation has its own five-second limit. |
| `stop-pattern` | Omitted | Python regex tested against each newly read primary line, including lines omitted from excerpts. |
| `stop-file` | Omitted | Marker file whose presence signals the watcher to stop. |

The watcher checks files once a second. It prints new lines plus one prior line
for continuity, capped separately for each file. A quiet log repeats its last
line. Counts reflect complete newline-terminated records, and per-minute rates
use actual elapsed time since the previous heartbeat and since watcher startup.
Only the primary log controls adaptive cadence, which is capped at one
regular heartbeat per second. A final stop snapshot can appear sooner.

## Discover a log path

Literal paths are relative to the caller's workspace unless absolute. The
watcher waits for missing paths. For a dynamically named run directory, use a
Bash finder instead. This Tiny Tapeout example assumes a clean workspace with
one matching run.

```yaml
with:
  log-finder: |
    if [[ -d runs ]]; then
      find runs -type f -name flow.log -print -quit
    fi
```

Commands run from the workspace. Use trusted workflow code for discovery and
print a single path on stdout. Exit `0` with empty stdout to retry or exit
nonzero to give up on that file. Use stderr for the failure reason. If a path
is returned before the file appears, the watcher checks it between attempts.
Finder attempts are spaced by at least five seconds, and individual
commands that take longer than five seconds are terminated and retried.
The watcher keeps tailing any resolved paths while commands run.

An unavailable primary log ends the watcher with an error. An unavailable
warning or error log is shown as such in the summary while monitoring continues.

## Stop automatically

Either `stop-pattern` or `stop-file` triggers a final snapshot and successful
exit. A producer or a separate background step can create the marker after
the last log write. Use a run-specific marker path to avoid matching a file
left by an earlier run. Keep `cancel:` as a fallback when the build ends
without either signal. Normal cancellation can occur between heartbeats.

## Demo and publishing

Push this directory, including `.github/`, to a GitHub repository. Run
**Actions → LibreLane progress demo → Run workflow**. **Quick** runs for
three minutes. The standard demo runs for two hours. Both upload the mock
logs after the build. The demo uses the checked-out action via `uses: ./`.

To let other repositories call the action, make the action repository
accessible to those workflows and publish a ref such as `v1`. Use that ref
in place of the placeholder in the quick start.
