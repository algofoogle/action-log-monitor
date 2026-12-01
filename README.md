# Action Log Monitor

Summarise a growing log in a separate, live GitHub Actions step. The producer
and monitor run in the same job and need access to the same files. The action
uses Bash and Python 3 on Linux runners, including GitHub-hosted Ubuntu.

## Quick start

Insert the monitor immediately before your long-running **step**. Keep your
existing build command or action in that step. Put the cancellation step after
it and point `cancel` at the monitor's `id`.

```yaml
- name: Live build progress
  id: build_progress
  uses: algofoogle/action-log-monitor@v0p2 # or whichever version tag is newest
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
still has its own output. With `continue-on-error: true`, monitor errors
do not fail the build.

## Inputs

Choose one mode per invocation after applying any config-file values.
**File mode** requires exactly one of `log` and `log-finder`.
**Sequence mode** requires both `sequence-root` and `sequence-patterns`.
Use separate invocations to run both modes in the same job.

| Input | Default | Behaviour |
| --- | --- | --- |
| `config-file` | Omitted | YAML config path, or an `@alm/` path for a bundled template. Non-empty workflow inputs override config values. |
| `log` or `log-finder` | Omitted | Primary log path or Bash path finder. Supply one in file mode. |
| `warning-log` or `warning-log-finder` | Omitted | Optional warning log path or Bash path finder in file mode. |
| `error-log` or `error-log-finder` | Omitted | Optional error log path or Bash path finder in file mode. |
| `sequence-root` | Omitted | Root directory to scan in sequence mode. |
| `sequence-patterns` | Omitted | Python regexes matched against complete paths relative to the sequence root. Use one per line, or an array in a config file. |
| `sequence-summary-style` | `detailed` | Use `compact` for a one-row sequence timeline. |
| `sequence-heartbeat-seconds` | `300` | Repeat a compact foreground row at this interval while the group stays foreground. `0` disables timed repeats. |
| `summary-timezone` | `UTC` | IANA timezone for compact timestamps, such as `Australia/Adelaide`. |
| `sequence-sort` | Built-in stage/substage ordering | Optional named capture sort directives. Use one per line, or an array in a config file. |
| `sequence-group-by` | Omitted | Optional capture from `sequence-sort` that groups foreground logs. With built-in ordering, numbered stages supply the groups. |
| `trigger-seconds` | `120` | Normal heartbeat interval in seconds. Minimum 1. |
| `trigger-lines` | `120` (compact: `0`) | Report early after this many new lines in the primary log or across the sequence. Use `0` to disable the line-count trigger. |
| `snapshot-lines` | `10` | Maximum excerpt lines per primary or sequence log. Some sequence discovery excerpts are capped at three lines. Use `0` for counts and rates only. |
| `overlap-lines` | `1` | Previously reported lines to include in regular excerpts. Set to `0` for new lines only. Handoff and final tails do not use overlap. |
| `diagnostic-snapshot-lines` | Same as `snapshot-lines` | Per-file excerpt limit for warning and error logs. Use `0` for counts and rates only. |
| `show-line-numbers` | `true` | Prefix each excerpt with its source line number. |
| `show-log-paths` | `false` | Prefix each excerpt with its source path, before the line number when enabled. Sequence paths are relative to the sequence root. |
| `finder-timeout-seconds` | `0` | Time from monitor start to find each configured file in file mode or the first matching file in sequence mode. Zero waits indefinitely. Individual Bash finder attempts have a separate five-second limit. |
| `stop-pattern` | Omitted | Stop on a regex match in newly read primary or sequence lines, including lines omitted from excerpts. |
| `stop-file` | Omitted | Stop and take a final snapshot when this marker file appears. |
| `final-snapshots` | `changed` | In sequence mode, report new or changed files and the foreground group on explicit stop. Use `all` to include every matched file or `foreground` to include only foreground logs. |
| `final-snapshot-lines` | Normal excerpt limit | Shutdown tail length per file. Set to `0` for final counts only. |
| `final-extra-logs` | Omitted | Additional paths read at shutdown. Use one per line in workflow YAML or a YAML array in a config file. |

The monitor checks files once a second. Regular excerpts show new lines
plus up to `overlap-lines` previously reported lines, bounded by the
excerpt limit. A quiet log shows up to the configured overlap.
Per-minute rates use actual elapsed time. Elapsed time is also
displayed in hours, minutes and seconds. In sequence mode, foreground
and handoff summaries show how long a file has been in the foreground
as observed by the monitor. This is measured at poll time.

For a lean background step, set `snapshot-lines: '0'`. All primary and
sequence excerpts are suppressed, including handoff tails. Final tails also stay hidden unless you set a
separate `final-snapshot-lines` limit.
Warning and error excerpts inherit that limit unless you override
`diagnostic-snapshot-lines`. Counts, rates and event headings still appear.
On explicit stop, the final count includes an unterminated last line.

## Discover a log path

Literal paths are relative to the caller's workspace unless absolute. The
monitor waits for missing paths. For a dynamically named run directory, use a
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
is returned before the file appears, the monitor checks it between attempts.
Finder attempts are spaced by at least five seconds, and individual
commands that take longer than five seconds are terminated and retried.
The monitor keeps tailing any resolved paths while commands run.

An unavailable primary log ends the monitor with an error. An unavailable
warning or error log is shown as such in the summary while monitoring continues.

## Stop automatically

Either `stop-pattern` or `stop-file` triggers a final snapshot and successful
exit. A producer or a separate background step can create the marker after
the last log write. Use a run-specific marker path to avoid matching a file
left by an earlier run. Keep `cancel:` as a fallback when the build ends
without either signal. Normal cancellation can occur between heartbeats.

## Demo

Push this directory, including `.github/`, to a GitHub repository. Run
**Actions → LibreLane progress demo → Run workflow**. **Quick** runs for
three minutes. The standard demo runs for two hours. Both upload the mock
logs after the build. The demo uses the checked-out action via `uses: ./`.

## Follow a sequence of tool logs

Use a second background step for detailed tool output when your workflow
already has a monitor for its run-wide log. You can also use sequence mode
on its own. Each invocation gets an independently expandable log in the
GitHub Actions job. For example, group STA logs in one step and general
tool output in another by giving them different patterns.

```yaml
- name: LibreLane overview
  id: overview
  uses: algofoogle/action-log-monitor@v0p2 # or whichever version tag is newest
  background: true
  continue-on-error: true
  with:
    log: runs/wokwi/flow.log
    warning-log: runs/wokwi/warning.log
    error-log: runs/wokwi/error.log
    stop-file: ${{ runner.temp }}/alm-${{ github.run_id }}-${{ github.run_attempt }}.done

- name: LibreLane tool progress
  id: tools
  uses: algofoogle/action-log-monitor@v0p2 # or whichever version tag is newest
  background: true
  continue-on-error: true
  with:
    sequence-root: runs/wokwi
    sequence-patterns: |
      ^(?P<stage>\d+)-([^/]+)/\2\.log$
      ^(?P<stage>\d+)-[^/]+/(?P<substage>\d+)-([^/]+)/\3\.log$
      ^(?P<stage>\d+)-[^/]+/[^/]+/(?:sta|rcx)\.log$
    show-log-paths: 'true'
    final-snapshots: all
    stop-file: ${{ runner.temp }}/alm-${{ github.run_id }}-${{ github.run_attempt }}.done

# Keep the existing Tiny Tapeout Build GDS step here.

- name: Signal end of hardening
  if: ${{ !cancelled() }}
  env:
    ALM_DONE: ${{ runner.temp }}/alm-${{ github.run_id }}-${{ github.run_attempt }}.done
  run: touch -- "$ALM_DONE"

- name: Wait for final log snapshots
  wait: [overview, tools]
```

Supply both `sequence-root` and `sequence-patterns` for sequence mode.
Match one Python regex per line against the entire relative path, with
`/` separators. Optional numeric groups named `stage` and `substage`
order newly discovered stages and substages. Logs in the same numbered
stage remain peers. With no stage group, files advance in discovery order,
with modification time and path breaking ties within a scan. When combining
numbered and unnumbered patterns, numbered stages take precedence for the
foreground view.

Each scan finds all matching files still on disk, including stages that
started and finished between polls. Each known file has its own read cursor.
A later stage takes over the foreground, and the outgoing stage gets a
handoff snapshot. Each sequence event names its source file on the same
line. An empty new log displays `waiting for output`. Later writes to older logs still count and can appear in
subsequent updates. `trigger-lines` uses the total growth across sequence
files. `finder-timeout-seconds` limits the wait for the first matching file.

Set `show-log-paths: 'true'` in either mode to put the path before the source
line number on each excerpt. Sequence paths are relative to the root.

The example uses `runner.temp` in step-level inputs and environment.
For a shared marker set in job-level `env:`, use a workspace-relative
path such as `.alm-${{ github.run_id }}-${{ github.run_attempt }}.done`.
GitHub makes the `runner` context available to steps after runner assignment.

When the producer has exited and flushed its logs, a shared `stop-file`
lets each monitor scan and read once more, including a final line without a
newline. In sequence mode, `final-snapshots: changed` (the default) shows
newly discovered or changed files and the foreground stage.
`final-snapshots: all` shows the final tail of every matched file.
A `stop-pattern` can also end sequence mode when any matched log contains
the pattern. Use a completion marker for a final read after the producer
has closed its files. For workflows that do not need a final snapshot,
the usual `cancel:` step is enough.

### Compact sequence timeline

Set `sequence-summary-style: compact` for a comma-separated progress
timeline. With `snapshot-lines: 0`, regular updates contain no excerpts.

```yaml
sequence-summary-style: compact
sequence-heartbeat-seconds: 300
summary-timezone: Australia/Adelaide
snapshot-lines: 0
# trigger-lines: 100000  # Optional early update after a foreground burst
```

ALM prints the timezone and startup UTC offset once, followed by aligned
timestamp, monitored time, foreground time and line count headers.
Each row continues with the relative filename. Elapsed seconds use a
five-digit minimum field and line counts use a six-digit minimum field.
Timestamps omit the offset and follow the selected timezone's rules.

Every newly discovered file gets a row in sequence order. A file found
behind the current stage is marked as a late discovery. On handoff,
the first row for the new foreground group includes the outgoing totals
if they differ from the last foreground report. Other already-discovered
files that gained lines are summarised together.

A timed update repeats one representative foreground filename. Peer arrivals
and line-count updates leave the timed schedule anchored to the foreground
group's start. The line-count trigger is off by default in compact mode.
When enabled, it uses new lines across the foreground group since the last
foreground row. If both triggers are due together, they produce one row.
`trigger-seconds` controls detailed output. Final reports still use the
configured final snapshot selection and tail length.

### Custom sequence sorting

Use named Python regex captures with `sequence-sort`. Put one
`capture type direction` directive on each line, from most to least
significant. For example:

```yaml
sequence-patterns: |
  ^(?P<stage>\d+)-(?P<tool>[^/]+)/(?P=tool)\.log$
  ^(?P<stage>\d+)-[^/]+/(?P<substage>\d+)-(?P<tool>[^/]+)/(?P=tool)\.log$
  ^(?P<stage>\d+)-[^/]+/(?P<corner>[^/]+)/(?:sta|rcx)\.log$
sequence-sort: |
  stage numeric asc
  substage numeric asc
  corner text asc
sequence-group-by: stage
```

- `numeric` sorts integer captures by value, including signed integers.
- `text` sorts lexicographically after Unicode case folding.
- `codepoint` sorts lexicographically by Unicode code point, preserving case.
- Each key accepts `asc` or `desc`. Missing values sort after present
  values in either direction. If both are missing, the next key decides.
  Relative path breaks remaining ties.

Each key must be declared in at least one pattern, and every path uses the
first matching pattern. A grouped monitor takes its foreground from the
last present value of the grouping key in that key's declared direction.
All files with that value are foreground peers, ordered by the sort
directives. Files without the grouping capture still count and get discovery
updates. Without grouping, the last sorted file with a captured sort value is
foreground. If no file has the relevant capture yet, foreground follows
discovery order.

Omit both options to keep the built-in numeric `stage` and `substage`
ordering used in the basic LibreLane example.

## Config files and bundled templates

Use `config-file` to load a flat YAML mapping of action inputs. The following
examples are alternatives. Add the chosen steps to the same job as your build.
Start the monitor before the build, and use the monitor's `id` in a `cancel:`
step afterwards, or use the stop marker and `wait:` pattern above. Use the latest published ALM tag in the `uses:` lines.

### Config committed to your project

A relative path is resolved from the caller's `GITHUB_WORKSPACE`. Run checkout
first so the file is available when the monitor starts.

```yaml
- uses: actions/checkout@v6

- name: LibreLane progress
  id: progress
  uses: algofoogle/action-log-monitor@v0p2 # or whichever version tag is newest
  background: true
  continue-on-error: true
  with:
    config-file: .github/alm/librelane.yml
    trigger-seconds: '60'
```

For example, commit this as `.github/alm/librelane.yml`:

```yaml
log: runs/wokwi/flow.log
warning-log: runs/wokwi/warning.log
diagnostic-snapshot-lines: 0
```

If you check out your project using `path: design`, reference
`design/.github/alm/librelane.yml` and include `design/` in relative log paths
as needed. An absolute `config-file` path also works if the file is readable
on the same runner.

### Template bundled with ALM

Prefix the config path with `@alm/` to load it from the same checkout and ref
as ALM itself. Quote the value in YAML. This requires no extra checkout of
the ALM repository. Keep your normal project checkout before this step.

```yaml
- name: LibreLane tool progress
  id: tools
  uses: algofoogle/action-log-monitor@v0p2 # or whichever version tag is newest
  background: true
  continue-on-error: true
  with:
    config-file: '@alm/templates/tiny-tapeout-tools.yml'
    trigger-seconds: '60'
```

Use `@alm/templates/tiny-tapeout-overview.yml` for `flow.log` or
`@alm/templates/tiny-tapeout-tools.yml` for detailed tool logs, including
RC extraction corners. The tools template excludes nested STA corner logs.
Use `@alm/templates/tiny-tapeout-steps.yml` for counts and timings during
the run and long tails at shutdown.
For other LibreLane projects with the same log layout, override
`sequence-root` or `log` with the path for your workflow.

### Template from another repository or action

Check out the repository that publishes the template into a known workspace
subdirectory before starting ALM. This works for a repository that also
publishes an action. Replace the example repository, ref and template path
with the publisher's values.

```yaml
- uses: actions/checkout@v6

- name: Check out shared monitoring templates
  uses: actions/checkout@v6
  with:
    repository: other-org/build-action
    ref: v1
    path: .github/vendor/build-action
    persist-credentials: false

- name: Build progress
  id: progress
  uses: algofoogle/action-log-monitor@v0p2 # or whichever version tag is newest
  background: true
  continue-on-error: true
  with:
    config-file: .github/vendor/build-action/templates/librelane.yml
    sequence-root: runs/wokwi
```

The second checkout leaves your project at the workspace root. For a private
template repository, give that checkout a read-capable token for the
repository, for example `token: ${{ secrets.TEMPLATE_REPO_TOKEN }}`. If you
also run the other action and need matching templates, use the same ref for
its `uses:` and the template checkout. GitHub's implicit checkout for another
`uses:` step does not expose a public path to its files.

If a preceding action explicitly publishes a config path as an output, you
can use that path directly:

```yaml
- name: Prepare monitor config
  id: prepare_monitor
  uses: other-org/build-action/export-monitor-config@v1

- name: Build progress
  id: progress
  uses: algofoogle/action-log-monitor@v0p2 # or whichever version tag is newest
  background: true
  continue-on-error: true
  with:
    config-file: ${{ steps.prepare_monitor.outputs.config_path }}
```

This last example assumes the publisher provides that action and output. The
export step must finish before ALM starts, and the output must point to a
readable file on the same runner. ALM resolves relative output paths from
the workspace.

### Config format and overrides

In a config file, `sequence-patterns`, `sequence-sort` and
`final-extra-logs` can be YAML
sequences with native comments or multiline strings. Other settings use
scalar values. Single-quote regexes in sequences to preserve backslashes.

```yaml
sequence-root: runs/wokwi
sequence-patterns:
  - '^(?P<stage>\d+)-(?P<tool>[^/]+)/(?P=tool)\.log$'  # Main tool logs
sequence-sort:
  - stage numeric asc  # Stage 2 before stage 10
sequence-group-by: stage
show-log-paths: true
```

Non-empty `with:` inputs override config-file values, which override the
built-in defaults. An explicit file path in `with:` also replaces that log's
finder from the template, and vice versa. An empty workflow input counts as
omitted. A list override replaces the whole list. Paths inside the config
remain relative to the caller's workspace. GitHub expressions belong in
workflow inputs because config files are parsed as plain YAML. Use config
files from sources you trust, especially if they supply Bash finders.

ALM only needs PyYAML when reading a config file. If the runner's Python
does not have it, the action installs it in a temporary virtual environment.

## Full Tiny Tapeout workflow with all three templates

This complete `.github/workflows/gds.yaml` example runs the Build GDS job
for a SKY130 Tiny Tapeout project. Keep your project's shuttle tag and
any existing Build GDS inputs. If your repository has downstream jobs such
as precheck, gate-level tests or a viewer, keep them alongside the `gds` job.

```yaml
name: gds

on:
  push:
  workflow_dispatch:

jobs:
  gds:
    runs-on: ubuntu-24.04
    env:
      ALM_DONE: .alm-${{ github.run_id }}-${{ github.run_attempt }}.done

    steps:
      - name: Check out design
        uses: actions/checkout@v6
        with:
          submodules: recursive

      - name: LibreLane overview
        id: librelane_overview
        uses: algofoogle/action-log-monitor@v0p2 # or whichever version tag is newest
        background: true
        continue-on-error: true
        with:
          config-file: '@alm/templates/tiny-tapeout-overview.yml'
          stop-file: ${{ env.ALM_DONE }}

      - name: LibreLane tool progress
        id: librelane_tools
        uses: algofoogle/action-log-monitor@v0p2 # or whichever version tag is newest
        background: true
        continue-on-error: true
        with:
          config-file: '@alm/templates/tiny-tapeout-tools.yml'
          stop-file: ${{ env.ALM_DONE }}

      - name: LibreLane progress and final tails
        id: librelane_final
        uses: algofoogle/action-log-monitor@v0p2 # or whichever version tag is newest
        background: true
        continue-on-error: true
        with:
          config-file: '@alm/templates/tiny-tapeout-steps.yml'
          stop-file: ${{ env.ALM_DONE }}

      - name: Build GDS
        uses: TinyTapeout/tt-gds-action@ttsky26d
        with:
          pdk: sky130A

      - name: Signal end of hardening
        if: ${{ !cancelled() }}
        run: touch -- "$ALM_DONE"

      - name: Wait for final log snapshots
        wait: [librelane_overview, librelane_tools, librelane_final]
```

- **LibreLane overview** follows `runs/wokwi/flow.log`.
- **LibreLane tool progress** shows excerpts from sequenced tool logs,
  including RC extraction and antenna-repair substeps.
- **LibreLane progress and final tails** shows a compact timeline during
  the build. At shutdown it prints up to 50 trailing lines per foreground
  log and per extra file (`flow.log`, `warning.log` and `error.log`).
  Missing extra files are listed as unavailable.

Open any monitor row in the job log. All three stop after the completion
marker, including on an ordinary Build GDS failure. To change the final
tail length, override `final-snapshot-lines` on the third step.
