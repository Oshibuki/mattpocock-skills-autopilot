"""Validation for the skill package: frontmatter, adapter registry, and upstream vendoring."""

import json
import re
from pathlib import Path

from ..state_machine import PHASES

FRONTMATTER_KEYS = {"name", "description", "disable-model-invocation", "argument-hint"}
NAME_PATTERN = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")


def parse_frontmatter(text):
    """Parse a minimal `--- key: value ---` block. Returns (mapping, errors)."""
    errors = []
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}, ["missing opening frontmatter delimiter"]
    end = None
    for index in range(1, len(lines)):
        if lines[index].strip() == "---":
            end = index
            break
    if end is None:
        return {}, ["missing closing frontmatter delimiter"]
    mapping = {}
    for line in lines[1:end]:
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if ":" not in line:
            errors.append(f"frontmatter line is not 'key: value': {line!r}")
            continue
        key, value = line.split(":", 1)
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ('"', "'"):
            value = value[1:-1]
        if key in mapping:
            errors.append(f"duplicate frontmatter key '{key}'")
        mapping[key] = value
    if "name" not in mapping:
        errors.append("frontmatter is missing 'name'")
    if "description" not in mapping:
        errors.append("frontmatter is missing 'description'")
    return mapping, errors


def _upstream_index(vendor_root):
    """Map skill name -> directory for every SKILL.md under vendor/mattpocock-skills/skills."""
    index = {}
    skills_root = Path(vendor_root) / "skills"
    if not skills_root.is_dir():
        return index
    for skill_md in skills_root.glob("*/*/SKILL.md"):
        mapping, _ = parse_frontmatter(skill_md.read_text(encoding="utf-8"))
        directory_name = skill_md.parent.name
        name = mapping.get("name") or directory_name
        index[name] = skill_md.parent
        if name != directory_name:
            index.setdefault(directory_name, skill_md.parent)
    return index


def validate_adapter(skill_dir):
    errors = []
    skill_md = Path(skill_dir) / "SKILL.md"
    if not skill_md.exists():
        return [f"{skill_dir.name}: missing SKILL.md"]
    text = skill_md.read_text(encoding="utf-8")
    mapping, fm_errors = parse_frontmatter(text)
    errors.extend(f"{skill_dir.name}: {error}" for error in fm_errors)
    for key in mapping:
        if key not in FRONTMATTER_KEYS:
            errors.append(f"{skill_dir.name}: unexpected frontmatter key '{key}'")
    name = mapping.get("name")
    if name and name != skill_dir.name:
        errors.append(f"{skill_dir.name}: frontmatter name '{name}' does not match directory name")
    if name and not NAME_PATTERN.match(name):
        errors.append(f"{skill_dir.name}: skill name must be kebab-case")
    description = mapping.get("description", "")
    if len(description) < 20:
        errors.append(f"{skill_dir.name}: description is too short to trigger reliably")
    if "vendor/mattpocock-skills" not in text and skill_dir.name != "autopilot":
        errors.append(
            f"{skill_dir.name}: adapter must reference the upstream skill under vendor/mattpocock-skills"
        )
    return errors


def validate_repo(project_root):
    root = Path(project_root).resolve()
    errors = []
    warnings = []
    stats = {}

    skills_root = root / "skills"
    vendor_root = root / "vendor" / "mattpocock-skills"
    registry_path = skills_root / "registry.json"

    if not vendor_root.is_dir():
        return {
            "ok": False,
            "errors": ["vendor/mattpocock-skills is missing"],
            "warnings": [],
            "stats": {},
        }

    upstream = _upstream_index(vendor_root)
    stats["upstream_skills"] = len(upstream)
    if len(upstream) < 28:
        errors.append(f"expected at least 28 vendored upstream skills, found {len(upstream)}")

    if not registry_path.exists():
        errors.append("skills/registry.json is missing")
        registry = {}
    else:
        try:
            registry = json.loads(registry_path.read_text(encoding="utf-8"))
        except ValueError as exc:
            errors.append(f"skills/registry.json is not valid JSON: {exc}")
            registry = {}

    adapter_entries = registry.get("adapters", []) if isinstance(registry, dict) else []
    stats["adapters"] = len(adapter_entries)
    seen_names = set()
    for entry in adapter_entries:
        name = entry.get("name", "")
        if name in seen_names:
            errors.append(f"duplicate adapter in registry: {name}")
        seen_names.add(name)
        kind = entry.get("kind")
        if kind not in ("orchestrator", "phase-adapter"):
            errors.append(f"registry adapter {name}: kind must be orchestrator or phase-adapter")
        if "phase" in entry:
            if entry.get("phase") not in PHASES:
                errors.append(f"registry adapter {name}: unknown phase {entry.get('phase')!r}")
        else:
            phases = entry.get("phases", [])
            if not phases or any(phase not in PHASES for phase in phases):
                errors.append(f"registry adapter {name}: phases must be a non-empty list of valid phases")
        adapter_dir = skills_root / name
        if not adapter_dir.is_dir():
            errors.append(f"registry adapter {name}: directory skills/{name} is missing")
        else:
            errors.extend(validate_adapter(adapter_dir))
        upstream_names = entry.get("upstream", [])
        if not upstream_names:
            errors.append(f"registry adapter {name}: lists no upstream skills")
        for upstream_name in upstream_names:
            if upstream_name not in upstream:
                errors.append(
                    f"registry adapter {name}: upstream skill '{upstream_name}' not found in vendor"
                )

    if "autopilot" not in seen_names:
        errors.append("registry is missing the autopilot entry")
    autopilot_dir = skills_root / "autopilot"
    if not autopilot_dir.is_dir():
        errors.append("skills/autopilot is missing")
    else:
        errors.extend(validate_adapter(autopilot_dir))

    # Every adapter directory on disk must be declared in the registry.
    if skills_root.is_dir():
        for child in sorted(skills_root.iterdir()):
            if child.is_dir() and child.name.startswith("auto-") and child.name not in seen_names:
                errors.append(f"skills/{child.name} is not declared in skills/registry.json")

    # Every upstream skill referenced by the router must exist in the vendored copy.
    from .. import router

    referenced = set()
    for kind, phases in router.ROUTE_SKILLS.items():
        for phase, names in phases.items():
            for upstream_name in names:
                referenced.add(upstream_name)
                if upstream_name not in upstream:
                    errors.append(
                        f"router references upstream skill '{upstream_name}' that is not vendored"
                    )
    stats["router_upstream_refs"] = len(referenced)
    stats["adapter_names"] = sorted(seen_names)

    required_references = [
        "decision-policy.md",
        "autonomy-levels.md",
        "recovery-contract.md",
        "phase-routing.md",
        "human-gates.md",
    ]
    for reference in required_references:
        path = root / "references" / reference
        if not path.exists() or path.stat().st_size == 0:
            errors.append(f"references/{reference} is missing or empty")

    return {"ok": not errors, "errors": errors, "warnings": warnings, "stats": stats}
