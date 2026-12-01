"""Summarise append-only logs from the caller's workspace."""

from collections import deque
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from functools import cmp_to_key
import os
from pathlib import Path
import re
import signal
import stat
import subprocess
import time
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


POLL_SECONDS = 1
FINDER_RETRY_SECONDS = 5
FINDER_COMMAND_TIMEOUT_SECONDS = 5


def single_line(value):
    """Keep text from logs and commands inside a single runner output line."""
    return "".join(char if char.isprintable() or char == "\t" else repr(char)[1:-1]
                   for char in value)


def run_finder(finder):
    with subprocess.Popen(
        ["bash", "-c", finder], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, errors="replace", start_new_session=True,
    ) as process:
        try:
            stdout, stderr = process.communicate(timeout=FINDER_COMMAND_TIMEOUT_SECONDS)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            process.communicate()
            return None, None, "finder command timed out; retrying"

    if process.returncode:
        details = single_line(stderr.strip())[:300]
        return None, f"finder command exited {process.returncode} {details}".rstrip(), None
    paths = stdout.strip().splitlines()
    if len(paths) > 1:
        return None, "finder command printed more than one path", None
    return Path(paths[0]) if paths else None, None, None


def duration(seconds):
    total = round(seconds)
    hours, remainder = divmod(total, 3600)
    minutes, seconds = divmod(remainder, 60)
    return f"{total}s ({hours:02d}h{minutes:02d}m{seconds:02d}s)"


class Log:
    def __init__(self, label, path, finder, limit, overlap, final_limit=None):
        self.label = label
        self.path = Path(path) if path else None
        self.finder = finder
        self.ready = False
        self.unavailable = None
        self.note = None
        self.pending = None
        self.retry_at = 0
        self.limit = limit
        self.lines = deque(maxlen=max(limit, final_limit or 0))
        self.overlap = overlap
        self.offset = self.count = self.total = self.reported = 0
        self.identity = None
        self.display_path = None

    def resolve(self, pool, now):
        if self.ready or self.unavailable:
            return
        if self.pending is not None and self.pending.done():
            self.path, self.unavailable, self.note = self.pending.result()
            self.pending = None
        if self.path is not None and self.path.is_file():
            try:
                with self.path.open("rb"):
                    self.ready = True
                    return
            except FileNotFoundError:
                pass
            except PermissionError:
                self.unavailable = "file is not readable"
        if self.finder and self.pending is None and not self.unavailable and now >= self.retry_at:
            self.pending = pool.submit(run_finder, self.finder)
            self.retry_at = now + FINDER_RETRY_SECONDS

    def poll(self, pattern=None, final=False):
        if not self.ready:
            return False
        try:
            if not self.path.is_file():
                return False
            stream = self.path.open("rb")
        except FileNotFoundError:
            return False

        matched = False
        with stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode):
                return False
            identity = (info.st_dev, info.st_ino)
            if identity != self.identity or info.st_size < self.offset:
                self.lines.clear()
                self.offset = self.count = 0
                self.identity = identity
            stream.seek(self.offset)
            # Read only the bytes present at the start of this poll.
            remaining = info.st_size - self.offset
            while remaining > 0:
                raw = stream.readline(remaining)
                if not raw or (not final and not raw.endswith(b"\n")):
                    break
                remaining -= len(raw)
                self.offset += len(raw)
                self.count += 1
                self.total += 1
                line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
                self.lines.append(line)
                if pattern and not matched:
                    matched = pattern.search(line) is not None
        return matched

    @property
    def added(self):
        return self.total - self.reported

    def summarize(self, period, elapsed, numbered, paths=False, tail=False, cap=None, event=None, foreground_seconds=None, rates=True):
        if not self.ready:
            status = f"unavailable ({self.unavailable})" if self.unavailable else "waiting for file"
            if not self.unavailable and self.note:
                status += f" ({self.note})"
            print(f"  {self.label} | {status}")
            return

        source = single_line(self.display_path or str(self.path))
        heading = f"{event} {source}" if event else f"{self.label} | {source}"
        if foreground_seconds is not None:
            heading += f" | foreground for {duration(foreground_seconds)}"
        if event and not self.count and not tail:
            print(f"  {heading} | waiting for output")
            return

        recent = self.added * 60 / period
        overall = self.total * 60 / elapsed
        counts = f"{self.count} lines"
        if rates:
            counts += (f" (+{self.added}) | {recent:.2f} lines/min since last heartbeat"
                       f" | {overall:.2f} lines/min overall")
        print(f"  {heading} | {counts}")
        self.excerpt(numbered, paths, tail=tail, cap=cap)
        self.reported = self.total

    def excerpt(self, numbered, paths, tail=False, cap=None):
        size = len(self.lines) if tail else min(len(self.lines), self.added + self.overlap)
        size = min(size, self.limit if cap is None else cap)
        if size:
            for number, line in enumerate(list(self.lines)[-size:], self.count - size + 1):
                prefix = single_line(self.display_path or str(self.path)) if paths else ""
                if numbered:
                    prefix = f"{prefix}:{number}" if prefix else str(number)
                if prefix:
                    prefix += " | " if paths else ": "
                print(f"    | {prefix}{single_line(line)}")


def option(name, default=""):
    return os.environ.get("LW_" + name) or default


def load_config():
    source = option("CONFIG_FILE")
    if not source:
        return
    try:
        import yaml
    except ImportError as error:
        raise ValueError("reading config-file requires PyYAML") from error

    if source.startswith("@alm/"):
        root = Path(__file__).resolve().parent
        path = (root / source.removeprefix("@alm/")).resolve()
        if not path.is_relative_to(root):
            raise ValueError("@alm/ config-file must stay inside the action directory")
    else:
        path = Path(source)
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as error:
        raise ValueError(f"invalid YAML in config-file {source}: {error}") from error
    if not isinstance(data, dict):
        raise ValueError("config-file must contain a mapping of ALM inputs")

    allowed = {
        "log",
        "log-finder",
        "warning-log",
        "warning-log-finder",
        "error-log",
        "error-log-finder",
        "trigger-seconds",
        "trigger-lines",
        "snapshot-lines",
        "overlap-lines",
        "diagnostic-snapshot-lines",
        "show-line-numbers",
        "finder-timeout-seconds",
        "stop-pattern",
        "stop-file",
        "sequence-root",
        "sequence-summary-style",
        "sequence-heartbeat-seconds",
        "summary-timezone",
        "sequence-patterns",
        "show-log-paths",
        "final-snapshots",
        "final-snapshot-lines",
        "final-extra-logs",
        "sequence-sort",
        "sequence-group-by",
    }
    lists = {"sequence-patterns", "sequence-sort", "final-extra-logs"}
    overrides = {key for key in allowed if option(key.upper().replace("-", "_"))}
    for key, value in data.items():
        if key not in allowed:
            raise ValueError(f"unknown config-file input: {key}")
        if value is None:
            continue
        if isinstance(value, list) and key in lists and all(isinstance(item, str) for item in value):
            value = "\n".join(value)
        elif isinstance(value, bool):
            value = str(value).lower()
        elif isinstance(value, (str, int)):
            value = str(value)
        else:
            raise ValueError(f"invalid value type for config-file input: {key}")

        name = key.upper().replace("-", "_")
        if key in ("log", "warning-log", "error-log") and key + "-finder" in overrides:
            continue
        if key in ("log-finder", "warning-log-finder", "error-log-finder") and key.removesuffix("-finder") in overrides:
            continue
        if not option(name):
            os.environ["LW_" + name] = value


def integer(name, default, minimum=0):
    raw = option(name)
    try:
        value = int(raw) if raw else default
    except ValueError:
        value = -1
    if value < minimum:
        raise ValueError(f"{name.lower().replace('_', '-')} must be an integer >= {minimum}")
    return value


def configured_log(label, key, limit, overlap, final_limit, required=False):
    path, finder = option(key), option(key + "_FINDER")
    if (path and finder) or (required and not (path or finder)):
        name = key.lower().replace("_", "-")
        raise ValueError(f"specify {'exactly' if required else 'at most'} one of {name} and {name}-finder")
    if path or finder:
        return Log(label, path, finder, limit, overlap, final_limit)
    return None


def boolean(name, default):
    value = option(name, default).lower()
    if value not in ("true", "false"):
        raise ValueError(f"{name.lower().replace('_', '-')} must be true or false")
    return value == "true"


class SequenceOrder:
    def __init__(self, patterns, directives, group_by):
        self.keys = {}
        self.group_by = group_by
        names = {name for pattern in patterns for name in pattern.groupindex}
        for line in directives.splitlines():
            fields = line.split()
            if not fields:
                continue
            if len(fields) != 3:
                raise ValueError("sequence-sort expects: capture numeric|text|codepoint asc|desc")
            name, kind, direction = fields
            if name not in names or name in self.keys:
                raise ValueError(f"sequence-sort capture is unknown or repeated: {name}")
            if kind not in ("numeric", "text", "codepoint") or direction not in ("asc", "desc"):
                raise ValueError(f"invalid sequence-sort directive: {line}")
            self.keys[name] = (kind, direction)
        if group_by and group_by not in self.keys:
            raise ValueError("sequence-group-by must name a capture in sequence-sort")

    def values(self, groups, path):
        values = {}
        for name, (kind, _) in self.keys.items():
            value = groups.get(name)
            if value is not None:
                if kind == "numeric":
                    if not re.fullmatch(r"[+-]?\d+", value):
                        raise ValueError(f"sequence-sort capture {name} is not an integer in {path}")
                    value = int(value)
                elif kind == "text":
                    value = value.casefold()
            values[name] = value
        return values

    def compare(self, left, right, names):
        for name in names:
            a, b = left[name], right[name]
            if a == b:
                continue
            if a is None or b is None:
                return 1 if a is None else -1
            sign = -1 if a < b else 1
            return sign if self.keys[name][1] == "asc" else -sign
        return 0

    def compare_entries(self, left, right):
        return self.compare(left[1], right[1], self.keys) or (
            (left[2].display_path > right[2].display_path)
            - (left[2].display_path < right[2].display_path)
        )

    def foreground(self, entries, newest):
        if not entries:
            return []
        if self.group_by:
            name = self.group_by
            grouped = [entry for entry in entries if entry[1][name] is not None]
            if grouped:
                last = max(grouped, key=cmp_to_key(
                    lambda a, b: self.compare(a[1], b[1], (name,))
                ))[1][name]
                return [log for _, values, log in grouped if values[name] == last]
            return [newest]
        ranked = [entry for entry in entries if any(value is not None for value in entry[1].values())]
        return [ranked[-1][2] if ranked else newest]


def scan_sequence(root, patterns, known, limit, overlap, ordering, final_limit):
    candidates = []
    for directory, _, files in os.walk(root):
        for filename in files:
            path = Path(directory) / filename
            relative = path.relative_to(root).as_posix()
            if relative in known:
                continue
            match = next((match for pattern in patterns if (match := pattern.fullmatch(relative))), None)
            if not match:
                continue
            try:
                info = path.stat()
            except FileNotFoundError:
                continue
            if not stat.S_ISREG(info.st_mode):
                continue
            groups = match.groupdict()
            if ordering.keys:
                values = ordering.values(groups, relative)
                candidates.append((values, info.st_mtime_ns, relative, path))
                continue
            stage, substage = groups.get("stage"), groups.get("substage")
            if stage is not None and not stage.isdecimal():
                raise ValueError("sequence pattern stage must capture a number")
            if substage is not None and not substage.isdecimal():
                raise ValueError("sequence pattern substage must capture a number")
            order = (int(stage), int(substage or 0)) if stage is not None else None
            candidates.append((order, info.st_mtime_ns, relative, path))

    if ordering.keys:
        candidates.sort(key=lambda item: (item[1], item[2]))
    else:
        candidates.sort(key=lambda item: (item[0] is None, item[0] or (), item[1], item[2]))
    added = []
    for order, _, relative, path in candidates:
        log = Log("sequence", path, None, limit, overlap, final_limit)
        log.ready = True
        log.display_path = relative
        # Unnumbered logs advance in discovery order.
        rank = (1, order[0]) if not ordering.keys and order is not None else (0, len(known))
        known[relative] = (rank, order if ordering.keys else order or (), log)
        added.append(log)
    return added


def summarize_extra_logs(extras, shown, limit, numbered, paths):
    seen = {log.path.resolve() for log in shown if log.ready}
    for path in extras:
        resolved = path.resolve()
        if resolved in seen:
            continue
        seen.add(resolved)
        log = Log("extra", path, None, limit, 0)
        try:
            log.ready = path.is_file()
            if log.ready:
                log.poll(final=True)
        except OSError as error:
            print(f"  Final snapshot for {single_line(str(path))} | {single_line(str(error))}")
            continue
        if log.identity is None:
            print(f"  Final snapshot for {single_line(str(path))} | file unavailable")
            continue
        log.summarize(1, 1, numbered, paths, tail=True, event="Final snapshot for", rates=False)


def clock(seconds):
    hours, remainder = divmod(round(seconds), 3600)
    minutes, seconds = divmod(remainder, 60)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}"


class CompactSequence:
    def __init__(self, heartbeat, target, zone, numbered, paths):
        self.heartbeat = heartbeat
        self.target = target
        self.zone = zone
        self.numbered = numbered
        self.paths = paths
        self.active = {}
        self.next_heartbeat = None
        self.last_row = None
        self.line_baseline = {}
        self.reported = {}
        self.foreground_reported = {}

        offset = datetime.now(zone).strftime("%z")
        print(f"Timezone: {zone.key} (UTC{offset[:3]}:{offset[3:5]})")
        print(f"{'Timestamp':19}, {'Monitored time':>17}, {'fg time':>8}, {'Lines':>6}")

    def report(self, logs, new, foreground, now, elapsed, stopping):
        active = self.active
        switching = bool(foreground) and not any(log in active for log in foreground)
        handoff = [log for log in active if log not in foreground]
        if switching:
            self.next_heartbeat = now + self.heartbeat if self.heartbeat else None
        active_now = {log: active.get(log, now) for log in foreground}
        timed = self.next_heartbeat is not None and now >= self.next_heartbeat
        growth = sum(log.total - self.line_baseline.get(log, log.total) for log in foreground)
        burst = self.target and growth >= self.target and (
            self.last_row is None or now - self.last_row >= POLL_SECONDS
        )
        rows = [log for log in logs if log in new]
        if foreground and not stopping and (switching or timed or burst):
            if not any(log in active_now for log in rows):
                rows.append(foreground[0])
        if timed:
            intervals = int((now - self.next_heartbeat) // self.heartbeat) + 1
            self.next_heartbeat += intervals * self.heartbeat

        previous = ""
        if switching and handoff:
            counts = [(log.count, round(now - active[log])) for log in handoff]
            if any(pair != self.foreground_reported.get(log) for log, pair in zip(handoff, counts)):
                previous = f", previous: {sum(count for count, _ in counts)} lines in {clock(max(span for _, span in counts))}"
        existing = [
            log.total - self.reported[log] for log in logs
            if log in self.reported and log not in rows and log.total > self.reported[log]
            and not (previous and log in handoff)
        ]
        extra = f", ({len(existing)} existing logs +{sum(existing)} lines)" if existing else ""
        timestamp = datetime.now(self.zone).strftime("%Y-%m-%d %H:%M:%S") if rows else ""
        first_foreground = next((log for log in rows if log in active_now), None)
        last_active_index = max((index for index, log in enumerate(logs) if log in active), default=-1)
        late = set(logs[:last_active_index]) if last_active_index >= 0 else set()
        for index, log in enumerate(rows):
            foreground_seconds = now - active_now.get(log, now)
            suffix = previous if log is first_foreground else ""
            if log in late and log not in active_now:
                suffix += ", late discovery"
            if index == len(rows) - 1:
                suffix += extra
            print(f"{timestamp}, {round(elapsed):5d}s ({clock(elapsed)}), "
                  f"{clock(foreground_seconds)}, {log.count:6d}, {single_line(log.display_path)}{suffix}")
            log.excerpt(self.numbered, self.paths)
            log.reported = log.total
            if log in active_now:
                self.foreground_reported[log] = (log.count, round(foreground_seconds))

        if rows:
            self.reported = {log: log.total for log in logs}
        if first_foreground is not None or switching:
            self.last_row = now
            self.line_baseline = {log: log.total for log in foreground}
        else:
            self.line_baseline = {log: self.line_baseline.get(log, log.total) for log in foreground}
        self.active = active_now


def monitor_sequence(root, expressions, heartbeat, target, timeout, limit, overlap, numbered, paths,
                     pattern, marker, final_snapshots, final_limit, extras, compact):
    patterns = [re.compile(line.strip()) for line in expressions.splitlines() if line.strip()]
    if not patterns:
        raise ValueError("sequence-patterns must contain at least one regex")
    ordering = SequenceOrder(patterns, option("SEQUENCE_SORT"), option("SEQUENCE_GROUP_BY").strip())
    known = {}
    active = {}
    announced = set()
    started = last_report = time.monotonic()
    last_total = 0
    if compact is None:
        print(f"Watching log sequence in {single_line(str(root))} | baseline heartbeat {heartbeat}s")

    while True:
        stopping = marker is not None and marker.is_file()
        new = scan_sequence(root, patterns, known, limit, overlap, ordering, final_limit)
        if ordering.keys:
            entries = sorted(known.values(), key=cmp_to_key(ordering.compare_entries))
            foreground = ordering.foreground(entries, known[next(reversed(known))][2] if known else None)
        else:
            entries = sorted(known.values(), key=lambda entry: (entry[0], entry[1], entry[2].display_path))
            foreground = [log for rank, _, log in entries if rank == entries[-1][0]]
        logs = [log for _, _, log in entries]
        matched = False
        for log in logs:
            matched |= log.poll(pattern, final=stopping)
        if matched and not stopping:
            stopping = True
            for log in logs:
                log.poll(final=True)

        now = time.monotonic()
        elapsed = max(now - started, 1e-9)
        period = max(now - last_report, 1e-9)
        if compact is not None:
            active = compact.active
        handoff = [log for log in active if log not in foreground]
        first_output = [log for log in logs if log.count and log not in announced]
        total = sum(log.total for log in logs)
        delta = total - last_total
        failed = bool(timeout and not logs and elapsed >= timeout and not stopping)
        early = target and delta >= target
        if compact is not None:
            compact.report(logs, new, foreground, now, elapsed, stopping)
        if stopping or failed or (compact is None and (new or first_output or period >= heartbeat or early)):
            if compact is None:
                timestamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
                print(f"{timestamp} | monitor elapsed {duration(elapsed)} | sequence {total} lines (+{delta})"
                      f" | {60 * delta / period:.2f} lines/min since last heartbeat"
                      f" | {60 * total / elapsed:.2f} lines/min overall")
                if not logs:
                    print("  Waiting for a matching sequence log.")
            shown = set()
            if handoff and not stopping:
                for log in handoff:
                    log.summarize(period, elapsed, numbered, paths, tail=True, event="Handoff from",
                                  foreground_seconds=now - active[log])
                    shown.add(log)
            for log in logs:
                if stopping:
                    if (log in foreground or final_snapshots == "all"
                            or (final_snapshots == "changed" and (log.added or log in new or log in handoff))):
                        log.summarize(period, elapsed, numbered, paths, tail=True, cap=final_limit,
                                      event="Final snapshot for",
                                      foreground_seconds=now - active[log] if log in active else None)
                        shown.add(log)
                elif log in foreground or log in new or log in first_output or log.added:
                    if log in shown:
                        continue
                    if log in foreground:
                        event = "Following" if log in active else "Now following"
                    else:
                        event = "Discovered" if log in new else "Updated"
                    log.summarize(period, elapsed, numbered, paths,
                                  cap=None if log in foreground else min(3, limit), event=event,
                                  foreground_seconds=now - active.get(log, now) if log in foreground else None)
            announced.update(log for log in logs if log.count)
            active = {log: active.get(log, now) for log in foreground}
            last_total = total
            last_report = now
            if failed:
                print(f"No sequence log found within {timeout}s.")
                return 1
            if stopping:
                summarize_extra_logs(extras, shown, limit if final_limit is None else final_limit, numbered, paths)
                reason = "a sequence log matched stop-pattern" if matched else "stop-file appeared"
                print(f"Monitor stopped because {reason}.")
                return 0
        time.sleep(POLL_SECONDS)


def monitor(pool):
    heartbeat = integer("TRIGGER_SECONDS", 120, minimum=1)
    style = option("SEQUENCE_SUMMARY_STYLE", "detailed")
    if style not in ("detailed", "compact"):
        raise ValueError("sequence-summary-style must be detailed or compact")
    target = integer("TRIGGER_LINES", 0 if style == "compact" else 120)
    timeout = integer("FINDER_TIMEOUT_SECONDS", 0)
    limit = integer("SNAPSHOT_LINES", 10)
    overlap = integer("OVERLAP_LINES", 1)
    final_limit = integer("FINAL_SNAPSHOT_LINES", limit) if option("FINAL_SNAPSHOT_LINES") else None
    extras = [Path(line.strip()) for line in option("FINAL_EXTRA_LOGS").splitlines() if line.strip()]
    diagnostic_limit = integer("DIAGNOSTIC_SNAPSHOT_LINES", limit)
    numbered = boolean("SHOW_LINE_NUMBERS", "true")
    paths = boolean("SHOW_LOG_PATHS", "false")
    pattern = re.compile(option("STOP_PATTERN")) if option("STOP_PATTERN") else None
    marker = Path(option("STOP_FILE")) if option("STOP_FILE") else None
    root, expressions = option("SEQUENCE_ROOT"), option("SEQUENCE_PATTERNS")
    final_snapshots = option("FINAL_SNAPSHOTS", "changed")
    if final_snapshots not in ("changed", "all", "foreground"):
        raise ValueError("final-snapshots must be changed, all or foreground")
    if root or expressions:
        if not root or not expressions:
            raise ValueError("sequence mode requires sequence-root and sequence-patterns")
        if any(option(key + suffix) for key in ("LOG", "WARNING_LOG", "ERROR_LOG")
               for suffix in ("", "_FINDER")):
            raise ValueError("use a separate action step for file mode and sequence mode")
        compact = None
        if style == "compact":
            zone_name = option("SUMMARY_TIMEZONE", "UTC")
            try:
                zone = ZoneInfo(zone_name)
            except (ZoneInfoNotFoundError, ValueError) as error:
                raise ValueError(f"unknown summary-timezone: {zone_name}") from error
            compact = CompactSequence(integer("SEQUENCE_HEARTBEAT_SECONDS", 300), target, zone, numbered, paths)
        return monitor_sequence(Path(root), expressions, heartbeat, target, timeout, limit, overlap,
                                numbered, paths, pattern, marker, final_snapshots, final_limit, extras, compact)

    if option("SEQUENCE_SORT") or option("SEQUENCE_GROUP_BY"):
        raise ValueError("sequence-sort and sequence-group-by require sequence mode")

    if style == "compact":
        raise ValueError("compact summaries require sequence mode")

    primary = configured_log("primary", "LOG", limit, overlap, final_limit, required=True)
    diagnostics = (
        configured_log("warning", "WARNING_LOG", diagnostic_limit, overlap, final_limit),
        configured_log("error", "ERROR_LOG", diagnostic_limit, overlap, final_limit),
    )
    logs = [primary, *(log for log in diagnostics if log is not None)]
    started = last_report = time.monotonic()
    last_output = None
    print(f"Watching {len(logs)} log file(s) | baseline heartbeat {heartbeat}s"
          f" | early threshold {target if target else 'disabled'}")

    while True:
        now = time.monotonic()
        stopping = marker is not None and marker.is_file()
        before = primary.total
        matched = False
        for log in logs:
            log.resolve(pool, now)
            if timeout and not log.ready and not log.unavailable and now - started >= timeout:
                log.unavailable = f"file not found within {timeout}s"
            matched |= log.poll(pattern if log is primary else None, final=stopping)
        now = time.monotonic()
        if primary.total != before:
            last_output = now

        stop_reason = None
        if matched:
            stop_reason = "primary log matched stop-pattern"
        elif stopping:
            stop_reason = "stop-file appeared"

        if matched and not stopping:
            for log in logs:
                log.poll(final=True)

        period = now - last_report
        early = target and primary.added >= target and period >= POLL_SECONDS
        failed = primary.unavailable is not None and not stop_reason
        if stop_reason or failed or period >= heartbeat or early:
            elapsed = max(now - started, 1e-9)
            timestamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
            quiet = f" | last primary output observed {now - last_output:.0f}s ago" if last_output is not None else ""
            print(f"{timestamp} | monitor elapsed {duration(elapsed)}{quiet}")
            for log in logs:
                log.summarize(max(period, 1e-9), elapsed, numbered, paths, tail=bool(stop_reason),
                              cap=final_limit if stop_reason else None)
            last_report = now
            if failed:
                print("Monitor stopped because the primary log is unavailable.")
                return 1
            if stop_reason:
                summarize_extra_logs(extras, logs, limit if final_limit is None else final_limit, numbered, paths)
                print(f"Monitor stopped because {stop_reason}.")
                return 0
        time.sleep(POLL_SECONDS)


def main():
    workspace = os.environ.get("GITHUB_WORKSPACE")
    try:
        if workspace:
            os.chdir(workspace)
        load_config()
        with ThreadPoolExecutor(max_workers=3) as pool:
            return monitor(pool)
    except (OSError, ValueError, re.error) as error:
        print(f"Monitor error | {single_line(str(error))}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
