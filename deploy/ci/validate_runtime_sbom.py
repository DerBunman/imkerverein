"""Validate the project's minimum Trivy CycloneDX 1.7 image inventory contract.

This is not a full CycloneDX schema or provenance validation.
"""
import sys
from pathlib import Path

from vulnerability_gate import _nonempty, _read_json, safe_log_value

COMPONENT_TYPES = {
    "application", "framework", "library", "container", "platform", "operating-system",
    "device", "device-driver", "firmware", "file", "machine-learning-model", "data",
    "cryptographic-asset",
}


def valid_component(component):
    return (isinstance(component, dict) and isinstance(component.get("type"), str)
            and component["type"] in COMPONENT_TYPES and _nonempty(component.get("name"))
            and ("version" not in component or isinstance(component["version"], str)))


def validate(path, role):
    if role not in {"app", "postgres", "caddy"}:
        raise ValueError("Invalid image role")
    data = _read_json(Path(path))
    if (not isinstance(data, dict) or data.get("bomFormat") != "CycloneDX"
            or data.get("specVersion") != "1.7" or type(data.get("version")) is not int
            or data["version"] < 1):
        raise ValueError("Invalid CycloneDX header")
    metadata = data.get("metadata")
    component = metadata.get("component") if isinstance(metadata, dict) else None
    if (not valid_component(component) or component["type"] != "container"
            or component["name"] != f"/scan/{role}.tar"):
        raise ValueError("Missing or mismatched SBOM image component")
    components = data.get("components")
    if (not isinstance(components, list) or not components
            or not all(valid_component(item) for item in components)):
        raise ValueError("Missing or invalid SBOM component inventory")


if __name__ == "__main__":
    try:
        if len(sys.argv) != 3:
            raise ValueError("Expected role and SBOM path")
        validate(sys.argv[2], sys.argv[1])
    except (OSError, ValueError, TypeError, KeyError) as exc:
        print(f"Invalid runtime SBOM: {safe_log_value(exc)}", file=sys.stderr)
        sys.exit(2)
