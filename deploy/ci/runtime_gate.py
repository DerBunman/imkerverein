"""Apply development or strict release policy to the contextual runtime gate."""
import json
import subprocess
import sys
from pathlib import Path


def run(mode, role, report, context):
    if mode not in ("development", "release") or role not in ("app", "postgres", "caddy"):
        return 2
    try:
        # A stale output must never turn a failed invocation into valid evidence.
        Path(context).unlink(missing_ok=True)
        print("Individual image gate output only; it is not aggregate release qualification.", flush=True)
        result = subprocess.run(
            [sys.executable, "deploy/ci/vulnerability_gate.py", role, report, context],
            check=False,
        )
        if result.returncode not in (0, 1):
            return 2
        data = json.loads(Path(context).read_text())
        ready = data["release_ready"]
        if data["role"] != role or type(ready) is not bool or ready != (result.returncode == 0):
            return 2
        if result.returncode == 1 and mode == "development":
            print(f"::warning::WARNING: {role} has unresolved runtime CVEs; review before release. Not release-ready.",
                  file=sys.stderr)
            return 0
        return result.returncode
    except (OSError, ValueError, KeyError, TypeError):
        return 2


if __name__ == "__main__":
    if len(sys.argv) != 5:
        sys.exit(2)
    sys.exit(run(*sys.argv[1:]))
