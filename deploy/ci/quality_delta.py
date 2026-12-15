"""Local extended Ruff comparison of committed snapshots; no CI trigger."""
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory

RULES = "C90,PLR,SIM,B,PERF,DJ,PIE"
IMAGE = "imkerverein-app:dev"
MOUNT = Path("/repo")
FINDINGS = 1


def git(*args):
    return subprocess.check_output(["git", *args], text=True).strip()


def candidate(base):
    if not re.fullmatch(r"[0-9a-f]{40}", base):
        raise ValueError("QUALITY_BASE must be a full lowercase commit SHA")
    head = git("rev-parse", "HEAD")
    if git("status", "--porcelain"):
        raise ValueError("Commit or remove working-tree changes before quality comparison")
    subprocess.run(["git", "merge-base", "--is-ancestor", base, head], check=True)
    return head


def snapshot(ref, destination):
    destination.mkdir()
    with TemporaryDirectory() as work:
        archive = Path(work) / "snapshot.tar"
        with archive.open("wb") as stream:
            subprocess.run(["git", "archive", ref], stdout=stream, check=True)
        with tarfile.open(archive) as source:
            source.extractall(destination, filter="data")


def finding_counts(output):
    rows = json.loads(output)
    if not isinstance(rows, list):
        raise ValueError("Ruff report is not a JSON list")
    result = Counter()
    for row in rows:
        path = Path(row["filename"])
        relative = path.relative_to(MOUNT) if path.is_absolute() else path
        code, message = row["code"], row["message"]
        if not isinstance(code, str) or not code or not isinstance(message, str):
            raise ValueError("Invalid Ruff finding")
        result[(relative.as_posix(), code, message)] += 1
    return result


def docker(*args):
    env = {key: os.environ[key] for key in ("HOME", "PATH")}
    return subprocess.run(
        ["docker", "--context", "default", *args], env=env,
        capture_output=True, text=True, check=False,
    )


def scan(directory, image):
    result = docker(
        "run", "--rm", "--network", "none", "--read-only", "--cap-drop", "ALL",
        "--security-opt", "no-new-privileges",
        "--user", f"{os.getuid()}:{os.getgid()}",
        "-v", f"{directory}:/repo:ro", "-w", "/repo", "--entrypoint", "ruff", image,
        "check", "--no-cache", "--output-format", "json", "--select", RULES, ".",
    )
    if result.returncode not in (0, FINDINGS):
        raise RuntimeError(f"Ruff failed ({result.returncode}): {result.stderr}")
    counts = finding_counts(result.stdout)
    if bool(counts) != (result.returncode == FINDINGS):
        raise ValueError("Ruff exit status and JSON report disagree")
    return counts


def report(before, after):
    added, removed = after - before, before - after
    print(json.dumps({
        "baseline_findings": before.total(), "candidate_findings": after.total(),
        "added": added.total(), "removed": removed.total(),
    }, sort_keys=True))
    for (path, code, message), count in sorted(added.items()):
        print(f"+{count} {path}: {code} {message}")
    return FINDINGS if added else 0


def compare(base):
    head = candidate(base)
    inspected = docker("image", "inspect", "--format", "{{.Id}}", IMAGE)
    inspected.check_returncode()
    image = inspected.stdout.strip()
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", image):
        raise ValueError("Invalid local Ruff image ID")
    print(f"Quality comparison: {base} -> {head}; image={image}")
    with TemporaryDirectory(prefix="imker-quality-") as work:
        old, new = Path(work) / "base", Path(work) / "head"
        snapshot(base, old)
        snapshot(head, new)
        for directory in (old, new):
            config = directory / "pyproject.toml"
            if not config.is_file() or config.is_symlink():
                raise ValueError("Expected regular pyproject.toml in both snapshots")
        shutil.copyfile(new / "pyproject.toml", old / "pyproject.toml")
        return report(scan(old, image), scan(new, image))


if __name__ == "__main__":
    try:
        sys.exit(compare(sys.argv[1]))
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError, KeyError, TypeError, IndexError) as exc:
        sys.exit(f"Quality comparison failed: {exc}")
