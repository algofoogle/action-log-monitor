"""Summarise append-only logs from the caller's workspace."""

from collections import deque
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import os
from pathlib import Path
import re
import signal
import stat
import subprocess
import time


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


class Log:
    def __init__(self, label, path, finder, limit):
        self.label = label
        self.path = Path(path) if path else None
        self.finder = finder
        self.ready = False
        self.unavailable = None
        self.note = None
        self.pending = None
        self.retry_at = 0
        self.lines = deque(maxlen=limit)
        self.offset = self.count = self.total = self.reported = 0
        self.identity = None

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

    def poll(self, pattern=None):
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
            for raw in stream:
                if not raw.endswith(b"\n"):
                    break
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

    def summarize(self, period, elapsed, numbered):
        if not self.ready:
            status = f"unavailable ({self.unavailable})" if self.unavailable else "waiting for file"
            if not self.unavailable and self.note:
                status += f" ({self.note})"
            print(f"  {self.label} | {status}")
            return

        recent = self.added * 60 / period
        overall = self.total * 60 / elapsed
        print(f"  {self.label} | {single_line(str(self.path))} | {self.count} lines (+{self.added})"
              f" | {recent:.2f} lines/min since last heartbeat | {overall:.2f} lines/min overall")
        size = min(len(self.lines), self.added + 1)
        if size:
            for number, line in enumerate(list(self.lines)[-size:], self.count - size + 1):
                prefix = f"{number}: " if numbered else ""
                print(f"    | {prefix}{single_line(line)}")
        self.reported = self.total


def option(name, default=""):
    return os.environ.get("LW_" + name, default)


def integer(name, default, minimum=0):
    raw = option(name)
    try:
        value = int(raw) if raw else default
    except ValueError:
        value = -1
    if value < minimum:
        raise ValueError(f"{name.lower().replace('_', '-')} must be an integer >= {minimum}")
    return value


def configured_log(label, key, limit, required=False):
    path, finder = option(key), option(key + "_FINDER")
    if (path and finder) or (required and not (path or finder)):
        name = key.lower().replace("_", "-")
        raise ValueError(f"specify {'exactly' if required else 'at most'} one of {name} and {name}-finder")
    if path or finder:
        return Log(label, path, finder, limit)
    return None


def monitor(pool):
    heartbeat = integer("TRIGGER_SECONDS", 120, minimum=1)
    target = integer("TRIGGER_LINES", 120)
    timeout = integer("FINDER_TIMEOUT_SECONDS", 0)
    limit = integer("SNAPSHOT_LINES", 10)
    diagnostic_limit = integer("DIAGNOSTIC_SNAPSHOT_LINES", limit)
    numbered = option("SHOW_LINE_NUMBERS", "true").lower()
    if numbered not in ("true", "false"):
        raise ValueError("show-line-numbers must be true or false")
    pattern = re.compile(option("STOP_PATTERN")) if option("STOP_PATTERN") else None
    marker = Path(option("STOP_FILE")) if option("STOP_FILE") else None

    primary = configured_log("primary", "LOG", limit, required=True)
    diagnostics = (
        configured_log("warning", "WARNING_LOG", diagnostic_limit),
        configured_log("error", "ERROR_LOG", diagnostic_limit),
    )
    logs = [primary, *(log for log in diagnostics if log is not None)]
    started = last_report = time.monotonic()
    last_output = None
    print(f"Watching {len(logs)} log file(s) | baseline heartbeat {heartbeat}s"
          f" | early threshold {target if target else 'disabled'}")

    while True:
        now = time.monotonic()
        before = primary.total
        matched = False
        for log in logs:
            log.resolve(pool, now)
            if timeout and not log.ready and not log.unavailable and now - started >= timeout:
                log.unavailable = f"file not found within {timeout}s"
            matched |= log.poll(pattern if log is primary else None)
        now = time.monotonic()
        if primary.total != before:
            last_output = now

        stop_reason = None
        if matched:
            stop_reason = "primary log matched stop-pattern"
        elif marker is not None and marker.is_file():
            stop_reason = "stop-file appeared"

        period = now - last_report
        early = target and primary.added >= target and period >= POLL_SECONDS
        failed = primary.unavailable is not None
        if stop_reason or failed or period >= heartbeat or early:
            elapsed = max(now - started, 1e-9)
            timestamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
            quiet = f" | last primary output observed {now - last_output:.0f}s ago" if last_output is not None else ""
            print(f"{timestamp} | watcher elapsed {elapsed:.0f}s{quiet}")
            for log in logs:
                log.summarize(max(period, 1e-9), elapsed, numbered == "true")
            last_report = now
            if failed:
                print("Watcher stopped because the primary log is unavailable.")
                return 1
            if stop_reason:
                print(f"Watcher stopped because {stop_reason}.")
                return 0
        time.sleep(POLL_SECONDS)


def main():
    workspace = os.environ.get("GITHUB_WORKSPACE")
    try:
        if workspace:
            os.chdir(workspace)
        with ThreadPoolExecutor(max_workers=3) as pool:
            return monitor(pool)
    except (OSError, ValueError, re.error) as error:
        print(f"Watcher error | {single_line(str(error))}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
