import json
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path


def main() -> int:
    run = subprocess.run(
        [sys.executable, "-m", "mypy", "--no-pretty", "--no-color-output", "src"],
        capture_output=True,
        text=True,
        check=False,
    )
    if run.returncode == 0:
        print(run.stdout, end="")
        return 0
    diagnostics = re.findall(r"^(.+?):\d+(?::\d+)?: error: (.+)$", run.stdout, re.MULTILINE)
    if run.returncode != 1 or run.stderr or not diagnostics:
        print(run.stdout, end="")
        print(run.stderr, file=sys.stderr, end="")
        return run.returncode
    current = Counter(f"{path.replace(chr(92), '/')}: {message}" for path, message in diagnostics)
    baseline = Counter(json.loads(Path(__file__).with_name("mypy-baseline.json").read_text()))
    new = current - baseline
    for diagnostic, count in sorted(new.items()):
        print(f"{count}x {diagnostic}")
    print(f"{sum(current.values())} mypy diagnostics; {sum(new.values())} beyond the baseline")
    return int(bool(new))


if __name__ == "__main__":
    raise SystemExit(main())
