#!/usr/bin/env python3
"""Validate every persisted state file in a project's .amps directory against schemas."""

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from runtime.validators.state_validator import validate_workspace  # noqa: E402
from runtime.store import Workspace  # noqa: E402


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project", nargs="?", default=".", help="project root containing .amps/")
    parser.add_argument("--json", action="store_true", help="print the report as JSON")
    args = parser.parse_args(argv)
    report = validate_workspace(Workspace(args.project))
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(f"validate_state: {'OK' if report['ok'] else 'FAILED'} ({Path(args.project).resolve()})")
        for error in report["errors"]:
            print(f"  error: {error}")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
