"""Conservative change classification for development CI (no API path limits)."""
import os
import re
import subprocess
from collections.abc import Iterable
from pathlib import PurePosixPath

SHA = re.compile(r"[0-9a-f]{40}")
APP_SUFFIXES = {".py", ".html", ".css", ".js", ".svg", ".png", ".jpg", ".jpeg", ".webp", ".ico"}
FAST_CONFIG = {"src/config/urls.py", "src/config/views.py"}


def classify_paths(paths: Iterable[str]) -> str:
    mode = "docs"
    for path in paths:
        if path == "README.md" or (path.startswith("docs/") and path.endswith(".md")):
            continue
        if (
            path in FAST_CONFIG
            or path.startswith("tests/")
            or (
                path.startswith(("src/", "templates/", "static/"))
                and not path.startswith("src/config/")
                and PurePosixPath(path).suffix in APP_SUFFIXES
            )
        ):
            mode = "fast"
        else:
            return "full"
    return mode


def git(*args: str) -> bytes:
    return subprocess.check_output(["git", *args], stderr=subprocess.DEVNULL)


def classify_candidate(base: str, candidate: str, force: str) -> str:
    if force != "false" or not SHA.fullmatch(base) or not SHA.fullmatch(candidate):
        return "full"
    try:
        if git("rev-parse", "HEAD").decode().strip() != git(
            "rev-parse", f"{candidate}^{{commit}}"
        ).decode().strip():
            return "full"
        git("merge-base", "--is-ancestor", base, candidate)
        changed = git("diff", "--name-only", "--no-renames", "-z", base, candidate, "--")
        return classify_paths(os.fsdecode(path) for path in changed.split(b"\0") if path)
    except (OSError, subprocess.CalledProcessError, UnicodeError):
        return "full"


if __name__ == "__main__":
    print(classify_candidate(
        os.environ.get("BASE_SHA", ""),
        os.environ.get("CANDIDATE_SHA", ""),
        os.environ.get("FORCE_FULL", ""),
    ))
