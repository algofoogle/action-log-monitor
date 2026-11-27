"""Generate timestamped mock LibreLane diagnostics on a fixed schedule."""

from contextlib import ExitStack
from datetime import datetime, timezone
import os
from pathlib import Path
import sys
import time


def timestamp():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def main():
    scale = float(os.environ.get("DEMO_TIME_SCALE", "1"))
    run_dir = Path(os.environ.get("DEMO_RUN_DIR", "runs/demo"))
    run_dir.mkdir(parents=True)
    events = [
        (second, status, index)
        for status, period in (("OK", 2), ("Warning", 63), ("ERROR", 125))
        for index, second in enumerate(range(period, 7201, period), start=1)
    ]
    stages = [
        "01-yosys-synthesis",
        "02-openroad-floorplan",
        "03-openroad-globalplacement",
        "04-openroad-detailedrouting",
        "05-magic-drc",
        "06-netgen-lvs",
    ]
    stage_times = enumerate(stages)

    with ExitStack() as files:
        logs = {
            level: files.enter_context(
                (run_dir / name).open("w", encoding="utf-8", buffering=1)
            )
            for level, name in (
                ("all", "flow.log"),
                ("Warning", "warning.log"),
                ("ERROR", "error.log"),
            )
        }

        def log(message, level="OK"):
            line = f"{timestamp()}  {message}"
            print(line, file=logs["all"])
            if level in ("Warning", "ERROR"):
                print(line, file=logs[level])
                print(line, file=sys.stderr, flush=True)
            else:
                print(line, flush=True)

        started = time.monotonic()
        timeline = events + [(index * 1200, "Stage", stage) for index, stage in stage_times]
        tool_log = None
        for second, status, value in sorted(timeline, key=lambda event: event[0]):
            time.sleep(max(0, started + second * scale - time.monotonic()))
            if status == "Stage":
                if tool_log is not None:
                    print("Tool finished", file=tool_log)
                    tool_log.close()
                directory = run_dir / value
                directory.mkdir()
                tool_log = files.enter_context(
                    (directory / f"{value.split('-', 1)[1]}.log").open("w", buffering=1)
                )
                log(f"Starting {value}")
            elif status == "OK":
                line = f"{timestamp()}  Status OK  counter={value}"
                print(line, file=tool_log)
                print(line, flush=True)
            else:
                log(f"Status {status}  counter={value}", status)

        print("Final tool finished", file=tool_log, end="")
        log("Mock flow finished successfully")


if __name__ == "__main__":
    main()
