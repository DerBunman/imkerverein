"""Local synthetic media archive validation and restore; reject links/special files."""
import argparse
import shutil
import sys
import tarfile
import tempfile
from pathlib import Path, PurePosixPath

ROOT = Path("/app/media")
DIRECTORIES = {"public", "private"}


def validate(archive):
    seen = set()
    for member in archive.getmembers():
        path = PurePosixPath(member.name)
        if (
            path.is_absolute()
            or ".." in path.parts
            or not path.parts
            or path.parts[0] not in DIRECTORIES
            or not (member.isdir() or member.isfile())
            or (len(path.parts) == 1 and not member.isdir())
            or path in seen
        ):
            raise ValueError(f"Unexpected archive entry: {member.name}")
        seen.add(path)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("validate", "restore"))
    mode = parser.parse_args().mode
    with tempfile.TemporaryDirectory() as temp:
        path = Path(temp) / "media.tar"
        with path.open("wb") as target:
            shutil.copyfileobj(sys.stdin.buffer, target)
        with tarfile.open(path, "r:") as archive:
            validate(archive)
            if mode == "restore":
                stage = Path(temp) / "stage"
                stage.mkdir()
                archive.extractall(stage, filter="data")
                for name in sorted(DIRECTORIES):
                    destination = ROOT / name
                    for entry in destination.iterdir():
                        if entry.is_dir() and not entry.is_symlink():
                            shutil.rmtree(entry)
                        else:
                            entry.unlink()
                    source = stage / name
                    if source.exists():
                        shutil.copytree(source, destination, dirs_exist_ok=True)


if __name__ == "__main__":
    main()
