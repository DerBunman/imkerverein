"""Conservative change classification for development CI (no API path limits)."""
import os
import re
import subprocess
from collections.abc import Iterable
from pathlib import PurePosixPath

SHA = re.compile(r"[0-9a-f]{40}")
APP_SUFFIXES = {".py", ".html", ".css", ".js", ".svg", ".png", ".jpg", ".jpeg", ".webp", ".ico"}
FAST_CONFIG = {"src/config/urls.py", "src/config/views.py"}
DESIGN_SUFFIXES = {".html", ".css", ".js", ".svg", ".png", ".jpg", ".jpeg", ".webp", ".ico"}


def is_design_asset(path: str) -> bool:
    # Only standalone browser assets directly in the non-runtime preview directory.
    parsed = PurePosixPath(path)
    return parsed.parent == PurePosixPath("docs/design") and parsed.suffix in DESIGN_SUFFIXES


def classify_paths(paths: Iterable[str]) -> str:
    mode = "docs"
    for path in paths:
        if (
            path == "README.md"
            or (path.startswith("docs/") and path.endswith(".md"))
            or is_design_asset(path)
        ):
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


def classify_raw_diff(changed: bytes) -> str:
    """Reject special files and executable design assets rather than trusting suffixes."""
    if not changed:
        return "docs"
    fields = changed.split(b"\0")
    if fields.pop() != b"" or len(fields) % 2:
        return "full"
    paths = []
    for metadata, raw_path in zip(fields[::2], fields[1::2], strict=True):
        parts = metadata.split()
        if len(parts) != 5 or not parts[0].startswith(b":") or not raw_path:
            return "full"
        old_mode, new_mode = parts[0][1:], parts[1]
        if parts[4] not in {b"A", b"D", b"M"}:
            return "full"
        if {old_mode, new_mode} - {b"000000", b"100644", b"100755"}:
            return "full"
        path = os.fsdecode(raw_path)
        if path.startswith("docs/design/") and b"100755" in {old_mode, new_mode}:
            return "full"
        paths.append(path)
    return classify_paths(paths)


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
        changed = git("diff", "--raw", "--no-renames", "-z", base, candidate, "--")
        return classify_raw_diff(changed)
    except (OSError, subprocess.CalledProcessError, UnicodeError):
        return "full"


if __name__ == "__main__":
    print(classify_candidate(
        os.environ.get("BASE_SHA", ""),
        os.environ.get("CANDIDATE_SHA", ""),
        os.environ.get("FORCE_FULL", ""),
    ))
