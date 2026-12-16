"""Offline validation of the versioned roadmap (no credentials or network)."""
import argparse
import copy
import json
import re
from functools import cache
from pathlib import Path


def _index_tasks(plan):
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
    return nodes


def _version(nodes, key):
    return tuple(map(int, nodes[key]["release"][1:].split(".")))


def _validate_graph(nodes):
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
            if _version(nodes, dep) > _version(nodes, key):
                raise ValueError(f"Later release dependency: {key} -> {dep}")
            if nodes[key]["scope"] == "core" and nodes[dep]["scope"] != "core":
                raise ValueError(f"Optional/later dependency: {key} -> {dep}")
            visit(dep)
        active.remove(key)
        visited.add(key)

    for key in nodes:
        visit(key)


def _validate_requirements(plan, nodes):
    expected = {f"L-{n:02}" for n in range(1, 16)} | {"ORG-01", "ORG-02", "ORG-03"}
    if set(plan["requirements"]) != expected:
        raise ValueError("Requirement coverage mismatch")
    for req, keys in plan["requirements"].items():
        if not keys or len(set(keys)) != len(keys) or any(k not in nodes or nodes[k]["scope"] != "core" for k in keys):
            raise ValueError(f"Invalid requirement mapping: {req}")


def _validate_dependencies(nodes):
    @cache
    def ancestors(key):
        result = set()
        for dep in nodes[key]["depends"]:
            result.add(dep)
            result.update(ancestors(dep))
        return result

    missing = {k for k, t in nodes.items() if t["scope"] == "core"} - ancestors("77") - {"77"}
    if missing:
        raise ValueError(f"Core tasks not on Go-live path: {sorted(missing)}")
    for key, prereq in [("94", "61"), ("54", "61"), ("38", "47"), ("41", "166"), ("31", "166"), ("39", "34"), ("45", "34"), ("36", "18"), ("board-demo", "68"), ("board-integration", "board-demo"), ("76", "G5a"), ("77", "G5b"), ("G5b", "77-prep")]:
        if prereq not in ancestors(key):
            raise ValueError(f"Missing mandatory dependency: {key} -> {prereq}")
    # These are explicit cross-module contracts, not only transitive ordering.
    # #39 also reaches #34 through #38 -> #45; removing its direct edge
    # must still be rejected to keep the documented dependency visible.
    for key, prereq in (("39", "34"), ("45", "34")):
        if prereq not in nodes[key]["depends"]:
            raise ValueError(f"Missing explicit dependency: {key} -> {prereq}")
    for key, prereq in (("94-hardening", "62-hardening"), ("95-base", "94-hardening"),
                        ("67", "66-cash"), ("68", "182"), ("G3", "182"), ("G4", "182")):
        if prereq not in nodes[key]["depends"]:
            raise ValueError(f"Missing explicit finance hardening dependency: {key} -> {prereq}")
    for key in ("58", "59", "60", "63", "126", "135"):
        if nodes[key]["scope"] != "later" or "77" not in ancestors(key):
            raise ValueError(f"Payment automation must remain post-go-live: {key}")
    _validate_board_order(nodes, ancestors)


def _validate_board_order(nodes, ancestors):
    decisions = {f"B{n:02}" for n in range(1, 10)}
    for key in decisions:
        if "board-demo" not in ancestors(key) or key not in ancestors("board-integration"):
            raise ValueError(f"Incorrect board decision ordering: {key}")
    for gate in ("G1", "G2", "G3", "G4"):
        if "board-integration" not in ancestors(gate):
            raise ValueError(f"Missing board integration gate: {gate}")
    for key in nodes:
        if _version(nodes, key) < _version(nodes, "board-demo") and ancestors(key) & decisions:
            raise ValueError(f"Development blocked by board decision: {key}")


def _validate_historical_issues(plan, nodes):
    historical = plan["historical_issue_ids"]
    if len(set(historical)) != len(historical) or any(type(n) is not int or n <= 0 for n in historical):
        raise ValueError("Invalid historical issue IDs")
    if set(historical) & {t["issue"] for t in nodes.values() if "issue" in t}:
        raise ValueError("Historical issue is tracked as work")


def validate(plan):
    nodes = _index_tasks(plan)
    _validate_graph(nodes)
    _validate_requirements(plan, nodes)
    _validate_dependencies(nodes)
    _validate_historical_issues(plan, nodes)
    return len(nodes)


def validate_issues(plan, issues):
    """Check a complete, explicitly supplied gh issue list snapshot; never call the network."""
    index = {}
    for item in issues:
        number = item["number"]
        if type(number) is not int or number <= 0 or number in index:
            raise ValueError(f"Invalid/duplicate issue number: {number}")
        index[number] = item
    tracked = {t["issue"] for t in plan["tasks"] if "issue" in t}
    historical = set(plan["historical_issue_ids"])
    missing = (tracked | historical) - index.keys()
    if missing:
        raise ValueError(f"Missing issue IDs (snapshot must be complete): {sorted(missing)}")
    for number, item in index.items():
        title = item["title"]
        body = item.get("body") or ""
        if re.match(r"^\[TASK(?:-|\])", title) and number not in tracked | historical:
            raise ValueError(f"Untracked work package: #{number}")
        if number in tracked and not re.search(r"\[[ xX]\]|Akzeptanzkriterien|Abnahme|Acceptance", body, re.I):
            raise ValueError(f"No acceptance criteria marker: #{number}")
    return len(tracked)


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
    for index, change in enumerate((
        lambda p: p["tasks"].append(copy.deepcopy(p["tasks"][0])),
        lambda p: p["tasks"][0]["depends"].append("missing"),
        lambda p: p["tasks"][0]["depends"].append(p["tasks"][0]["id"]),
        lambda p: p["requirements"].pop("L-01"),
        lambda p: next(t for t in p["tasks"] if t["id"] == "94")["depends"].remove("61"),
        lambda p: next(t for t in p["tasks"] if t["id"] == "31")["depends"].remove("166"),
        lambda p: next(t for t in p["tasks"] if t["id"] == "39")["depends"].remove("34"),
        lambda p: next(t for t in p["tasks"] if t["id"] == "45")["depends"].remove("34"),
        lambda p: next(t for t in p["tasks"] if t["id"] == "77")["depends"].append("79"),
        lambda p: next(t for t in p["tasks"] if t["id"] == "G5b")["depends"].remove("76"),
        lambda p: next(t for t in p["tasks"] if t["id"] == "36")["depends"].append("B01"),
        lambda p: next(t for t in p["tasks"] if t["id"] == "G1")["depends"].remove("board-integration"),
        lambda p: next(t for t in p["tasks"] if t["id"] == "G3")["depends"].remove("182"),
        lambda p: next(t for t in p["tasks"] if t["id"] == "95-base")["depends"].remove("94-hardening"),
        lambda p: next(t for t in p["tasks"] if t["id"] == "126").update(scope="core"),
    ), start=1):
        candidate = copy.deepcopy(plan)
        change(candidate)
        try:
            validate(candidate)
        except ValueError:
            continue
        raise AssertionError(f"Invalid roadmap fixture {index} accepted")
    tracked = {t["issue"] for t in plan["tasks"] if "issue" in t}
    fixture = [{"number": n, "title": "[TASK] fixture", "body": "- [ ] test"} for n in sorted(tracked | set(plan["historical_issue_ids"]))]
    validate_issues(plan, fixture)
    for invalid in (fixture[:-1], fixture + [{"number": 999999, "title": "[TASK] untracked", "body": "- [ ] test"}]):
        try:
            validate_issues(plan, invalid)
        except ValueError:
            continue
        raise AssertionError("Invalid issue snapshot accepted")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--self-test", action="store_true")
    parser.add_argument("--issues", type=Path, help="Optional complete gh issue list JSON snapshot")
    parser.add_argument("--file", type=Path, default=Path(__file__).resolve().parents[1] / "roadmap.json")
    args = parser.parse_args()
    try:
        plan = load(args.file)
        count = validate(plan)
        if args.self_test:
            self_test(plan)
        if args.issues:
            print(f"Issue snapshot valid: {validate_issues(plan, load(args.issues))} tracked issues")
        print(f"Roadmap valid: {count} nodes; self-test: {args.self_test}")
    except (ValueError, KeyError, TypeError, OSError) as exc:
        parser.exit(1, f"Roadmap invalid: {exc}\n")


if __name__ == "__main__":
    main()
