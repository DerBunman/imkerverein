#!/usr/bin/env python3
"""Small atomic state helpers for production release records and environment files."""
from __future__ import annotations

import argparse
import datetime
import json
import os
import stat
import sys
import tempfile
from pathlib import Path


def fail(message: str) -> None:
    raise SystemExit(f"production state error: {message}")


def atomic_write_text(path: Path, content: str, mode: int = 0o600) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as handle:
        handle.write(content)
        temp_name = handle.name
    os.chmod(temp_name, mode)
    os.replace(temp_name, path)


def write_release(args: argparse.Namespace) -> None:
    migrations_file = Path(args.migrations_file)
    if not migrations_file.is_file() or migrations_file.is_symlink():
        fail("migrations file must be a regular file")
    migrations = [line.strip() for line in migrations_file.read_text(encoding="utf-8").splitlines() if line.strip()]
    payload = {
        "created_at": datetime.datetime.now(datetime.UTC).replace(microsecond=0).isoformat(),
        "instance_id": args.instance_id,
        "images": {"app": args.app, "postgres": args.postgres, "caddy": args.caddy},
        "migrations": migrations,
    }
    if args.backup_dir:
        payload["backup_dir"] = args.backup_dir
    atomic_write_text(Path(args.output), json.dumps(payload, indent=2, sort_keys=True) + "\n")


def read_field(path: Path, field: str) -> str:
    if path.is_symlink() or not path.is_file():
        fail(f"release record missing or invalid: {path}")
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        fail(f"invalid release record: {exc}")
    current = payload
    for part in field.split("."):
        if not isinstance(current, dict) or part not in current:
            fail(f"release record field missing: {field}")
        current = current[part]
    if not isinstance(current, str) or not current:
        fail(f"release record field is empty or invalid: {field}")
    return current


def update_env_images(args: argparse.Namespace) -> None:
    path = Path(args.env_file)
    if path.is_symlink() or not path.is_file():
        fail("environment file must be a regular non-symlink file")
    mode = stat.S_IMODE(path.stat().st_mode)
    if mode & 0o077:
        fail("environment file must not be accessible by group or others")
    replacements = {
        "APP_IMAGE": args.app,
        "POSTGRES_IMAGE": args.postgres,
        "CADDY_IMAGE": args.caddy,
    }
    seen = set()
    lines = []
    for line in path.read_text(encoding="utf-8").splitlines():
        key = line.split("=", 1)[0] if "=" in line and not line.lstrip().startswith("#") else None
        if key in replacements:
            if key in seen:
                fail(f"duplicate environment key: {key}")
            seen.add(key)
            lines.append(f"{key}={replacements[key]}")
        else:
            lines.append(line)
    if seen != set(replacements):
        missing = sorted(set(replacements) - seen)
        fail(f"environment file missing image keys: {', '.join(missing)}")
    atomic_write_text(path, "\n".join(lines) + "\n", mode=mode)


def migrations_match(args: argparse.Namespace) -> None:
    path = Path(args.release_file)
    if path.is_symlink() or not path.is_file():
        fail("release record missing or invalid")
    migrations_file = Path(args.migrations_file)
    if migrations_file.is_symlink() or not migrations_file.is_file():
        fail("migrations file missing or invalid")
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        expected = payload["migrations"]
    except (OSError, ValueError, KeyError, TypeError):
        fail("release record migrations missing")
    actual = [line.strip() for line in migrations_file.read_text(encoding="utf-8").splitlines() if line.strip()]
    if not isinstance(expected, list) or expected != actual:
        raise SystemExit(1)


def write_backup_metadata(args: argparse.Namespace) -> None:
    migrations_file = Path(args.migrations_file)
    migrations = []
    if migrations_file.is_file() and not migrations_file.is_symlink():
        migrations = [line.strip() for line in migrations_file.read_text(encoding="utf-8").splitlines() if line.strip()]
    payload = {
        "created_at": args.created_at,
        "instance_id": args.instance_id,
        "images": {"app": args.app, "postgres": args.postgres, "caddy": args.caddy},
        "migrations": migrations,
    }
    atomic_write_text(Path(args.output), json.dumps(payload, indent=2, sort_keys=True) + "\n")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)

    write_release_parser = sub.add_parser("write-release")
    write_release_parser.add_argument("--output", required=True)
    write_release_parser.add_argument("--instance-id", required=True)
    write_release_parser.add_argument("--app", required=True)
    write_release_parser.add_argument("--postgres", required=True)
    write_release_parser.add_argument("--caddy", required=True)
    write_release_parser.add_argument("--migrations-file", required=True)
    write_release_parser.add_argument("--backup-dir", default="")
    write_release_parser.set_defaults(func=write_release)

    read_parser = sub.add_parser("read-field")
    read_parser.add_argument("--file", required=True)
    read_parser.add_argument("--field", required=True)
    read_parser.set_defaults(func=lambda args: print(read_field(Path(args.file), args.field)))

    env_parser = sub.add_parser("update-env-images")
    env_parser.add_argument("--env-file", required=True)
    env_parser.add_argument("--app", required=True)
    env_parser.add_argument("--postgres", required=True)
    env_parser.add_argument("--caddy", required=True)
    env_parser.set_defaults(func=update_env_images)

    match_parser = sub.add_parser("migrations-match")
    match_parser.add_argument("--release-file", required=True)
    match_parser.add_argument("--migrations-file", required=True)
    match_parser.set_defaults(func=migrations_match)

    metadata_parser = sub.add_parser("write-backup-metadata")
    metadata_parser.add_argument("--output", required=True)
    metadata_parser.add_argument("--instance-id", required=True)
    metadata_parser.add_argument("--app", required=True)
    metadata_parser.add_argument("--postgres", required=True)
    metadata_parser.add_argument("--caddy", required=True)
    metadata_parser.add_argument("--migrations-file", required=True)
    metadata_parser.add_argument("--created-at", required=True)
    metadata_parser.set_defaults(func=write_backup_metadata)

    args = parser.parse_args(argv)
    args.func(args)
    return 0


if __name__ == "__main__":
    sys.exit(main())
