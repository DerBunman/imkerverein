"""Offline validation of the versioned roadmap (no credentials or network)."""
import argparse
import copy
import json
import re
from pathlib import Path


def validate(plan):
    if plan.get("version") != 1:
        raise ValueError("Unsupported schema")
    nodes = {}
    for task in plan["tasks"]:
        key = task["id"]
        if not isinstance(key, str) or not re.fullmatch(r"[A-Za-z0-9]+(?:-[A-Za-z0-9]+)*", key) or key in nodes:
            raise ValueError(f"Invalid/duplicate ID: {key}")
        if task["scope"] not in {"core", "later", "optional"}:
            raise ValueError(f"Invalid scope: {key}")
        if not re.fullmatch(r"v\d+\.\d+\.\d+", task["release"]):
            raise ValueError(f"Invalid release: {key}")
        if key[0].isdigit() and task.get("issue") != int(key.split("-")[0]):
            raise ValueError(f"Invalid issue mapping: {key}")
        if not isinstance(task["depends"], list) or len(set(task["depends"])) != len(task["depends"]):
            raise ValueError(f"Invalid dependencies: {key}")
        nodes[key] = task

    def version(key):
        return tuple(map(int, nodes[key]["release"][1:].split(".")))

    visited, active = set(), set()

    def visit(key):
        if key in active:
            raise ValueError(f"Cycle at {key}")
        if key in visited:
            return
        active.add(key)
        for dep in nodes[key]["depends"]:
            if dep not in nodes:
                raise ValueError(f"Unknown dependency: {key} -> {dep}")
            if version(dep) > version(key):
                raise ValueError(f"Later release dependency: {key} -> {dep}")
            if nodes[key]["scope"] == "core" and nodes[dep]["scope"] != "core":
                raise ValueError(f"Optional/later dependency: {key} -> {dep}")
            visit(dep)
        active.remove(key)
        visited.add(key)

    for key in nodes:
        visit(key)
    expected = {f"L-{n:02}" for n in range(1, 16)} | {"ORG-01", "ORG-02", "ORG-03"}
    if set(plan["requirements"]) != expected:
        raise ValueError("Requirement coverage mismatch")
    for req, keys in plan["requirements"].items():
        if not keys or len(set(keys)) != len(keys) or any(k not in nodes or nodes[k]["scope"] != "core" for k in keys):
            raise ValueError(f"Invalid requirement mapping: {req}")

    def ancestors(key):
        result = set()
        for dep in nodes[key]["depends"]:
            result.add(dep)
            result.update(ancestors(dep))
        return result

    # Early completed baseline/review and design exploration are not delivery blockers.
    exempt = {"17", "19", "20", "22", "23", "24", "147", "28"}
    missing = {k for k, t in nodes.items() if t["scope"] == "core"} - ancestors("77") - {"77"} - exempt
    if missing:
        raise ValueError(f"Core tasks not on Go-live path: {sorted(missing)}")
    for key, prereq in [("94", "61"), ("54", "61"), ("38", "47"), ("41", "166"), ("36", "B01"), ("76", "G5a"), ("77", "G5b")]:
        if prereq not in ancestors(key):
            raise ValueError(f"Missing mandatory dependency: {key} -> {prereq}")
    return len(nodes)


def load(path):
    def unique(pairs):
        out = {}
        for key, value in pairs:
            if key in out:
                raise ValueError(f"Duplicate JSON key: {key}")
            out[key] = value
        return out
    return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique)


def self_test(plan):
    for change in (
        lambda p: p["tasks"].append(copy.deepcopy(p["tasks"][0])),
        lambda p: p["tasks"][0]["depends"].append("missing"),
        lambda p: p["tasks"][0]["depends"].append(p["tasks"][0]["id"]),
        lambda p: p["requirements"].pop("L-01"),
        lambda p: next(t for t in p["tasks"] if t["id"] == "94")["depends"].remove("61"),
        lambda p: next(t for t in p["tasks"] if t["id"] == "77")["depends"].append("79"),
    ):
        candidate = copy.deepcopy(plan)
        change(candidate)
        try:
            validate(candidate)
        except ValueError:
            continue
        raise AssertionError("Invalid fixture accepted")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--self-test", action="store_true")
    parser.add_argument("--file", type=Path, default=Path(__file__).resolve().parents[1] / "roadmap.json")
    args = parser.parse_args()
    try:
        plan = load(args.file)
        count = validate(plan)
        if args.self_test:
            self_test(plan)
        print(f"Roadmap valid: {count} nodes; self-test: {args.self_test}")
    except (ValueError, KeyError, TypeError, OSError) as exc:
        parser.exit(1, f"Roadmap invalid: {exc}\n")


if __name__ == "__main__":
    main()
