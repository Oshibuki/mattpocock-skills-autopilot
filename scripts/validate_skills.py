#!/usr/bin/env python3
"""Validate the AMPS skill package: frontmatter, adapter registry and upstream vendoring."""

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from runtime.validators.skill_validator import validate_repo  # noqa: E402


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true", help="print the report as JSON")
    parser.add_argument("--root", default=str(ROOT), help="AMPS repository root")
    args = parser.parse_args(argv)
    report = validate_repo(args.root)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        status = "OK" if report["ok"] else "FAILED"
        print(f"validate_skills: {status}")
        print(f"  vendored upstream skills: {report['stats'].get('upstream_skills', 0)}")
        print(f"  adapters: {report['stats'].get('adapters', 0)} ({', '.join(report['stats'].get('adapter_names', []))})")
        print(f"  upstream refs used by router: {report['stats'].get('router_upstream_refs', 0)}")
        for error in report["errors"]:
            print(f"  error: {error}")
        for warning in report["warnings"]:
            print(f"  warning: {warning}")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
