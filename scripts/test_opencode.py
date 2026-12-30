#!/usr/bin/env python3
"""Drive real OpenCode processes through an isolated AMPS feature delivery."""

import argparse
import csv
import io
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GOAL = (
    "Implement a standard-library Python package catalog_export. Its export_rows(rows, "
    "include_archived=False) function returns CSV text with exactly id,name columns, "
    "preserving input order and CSV quoting/Unicode. By default include only rows whose "
    "active field is exactly True. include_archived=True includes all rows. Empty input "
    "returns the header. Add python3 -m catalog_export reading a JSON array from stdin, "
    "writing CSV to stdout, with --include-archived support. Invalid JSON exits 2 with "
    "a readable stderr message and no traceback. Use unittest and no dependencies."
)
GUIDANCE = """Use the AMPS autopilot instructions in skills/autopilot/SKILL.md and the
current phase adapter. Read the relevant upstream skills under vendor before acting.
You already have a signed AMPS identity. Use the amps executable on PATH. Start with
amps --json identity status and amps --json status. Every --agent/--actor must be your
signed subject. Human initialization and registration are already complete.
Never print environment variables or credentials. Never read .amps/trust, private
configuration, or files outside this project. Use amps to read and mutate run state.
Do not hand-edit .amps. Do not modify AGENTS.md, opencode.json, skills, vendor, or the
initial .gitignore. Do not push, access remote services, install dependencies, delegate
to more agents, or change models. All requirements are settled in the product goal.
Keep all implementation, tests, and planning documents committed before passing
evidence is recorded. Do not change files after evidence and before submit/review.
Do not weaken acceptance criteria or add always-passing dummy tests.
"""


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def sanitized(value):
    if isinstance(value, dict):
        kind = str(value.get("type", "")).lower()
        if "reasoning" in kind or "thinking" in kind:
            return None
        return {
            key: sanitized(item) for key, item in value.items()
            if not any(word in key.lower() for word in ("reasoning", "thinking", "apikey", "api_key", "authorization", "signature"))
        }
    if isinstance(value, list):
        return [sanitized(item) for item in value]
    if isinstance(value, str):
        value = re.sub(r"\bv1\.[A-Za-z0-9_.=-]+", "[agent credential redacted]", value)
        value = re.sub(r"\bht\.[A-Za-z0-9_-]+", "[human credential redacted]", value)
        value = re.sub(r"(?i)Bearer\s+[^\s\"']+", "Bearer [redacted]", value)
        return value
    return value


class OpenCodeWorkflow:
    def __init__(self, output, executable, timeout):
        self.output = output
        self.project = output / "catalog-export"
        self.executable = executable
        self.timeout = timeout
        self.env = os.environ.copy()
        for key in ("AMPS_HUMAN_TOKEN", "AMPS_IDENTITY_TOKEN", "AMPS_AGENT_ID", "AMPS_ROLE", "AMPS_INSTALL_CODE"):
            self.env.pop(key, None)
        self.env["PYTHONPATH"] = str(ROOT)
        self.stages = []

    def command(self, argv, env=None, check=True):
        result = subprocess.run(
            argv, cwd=str(self.project), env=env or self.env,
            text=True, capture_output=True, timeout=60,
        )
        if check and result.returncode:
            raise RuntimeError("command failed: " + shlex.join(argv) + "\n" + sanitized(result.stderr or result.stdout))
        return result

    def amps(self, *args):
        env = self.env.copy()
        tools = self.project / ".amps/tools"
        if (tools / "runtime").is_dir():
            env["PYTHONPATH"] = str(tools)
        result = self.command([sys.executable, "-B", "-m", "runtime.loop", "--json", *args], env=env)
        return json.loads(result.stdout)["data"]

    def prepare(self):
        self.output.mkdir(parents=True, exist_ok=True)
        self.project.mkdir()
        (self.project / "catalog_export").mkdir()
        (self.project / "catalog_export/__init__.py").write_text(
            "def export_rows(rows, include_archived=False):\n    raise NotImplementedError\n", encoding="utf-8"
        )
        (self.project / "README.md").write_text("# Catalog export\n\n" + GOAL + "\n", encoding="utf-8")
        (self.project / ".gitignore").write_text(".amps/\n__pycache__/\n*.pyc\n", encoding="utf-8")
        (self.project / "AGENTS.md").write_text(GUIDANCE, encoding="utf-8")
        shutil.copytree(ROOT / "skills", self.project / "skills")
        shutil.copytree(ROOT / "references", self.project / "references")
        shutil.copytree(ROOT / "vendor", self.project / "vendor")
        rules = [
            {"action": "external_directory", "resource": "*", "effect": "deny"},
            {"action": "read", "resource": ".amps/trust/*", "effect": "deny"},
            {"action": "edit", "resource": ".amps/*", "effect": "deny"},
            {"action": "subagent", "resource": "*", "effect": "deny"},
            {"action": "question", "resource": "*", "effect": "deny"},
            {"action": "webfetch", "resource": "*", "effect": "deny"},
            {"action": "websearch", "resource": "*", "effect": "deny"},
            {"action": "shell", "resource": "git push *", "effect": "deny"},
            {"action": "shell", "resource": "env", "effect": "deny"},
            {"action": "shell", "resource": "printenv *", "effect": "deny"},
        ]
        write_json(self.project / "opencode.json", {
            "$schema": "https://opencode.ai/config.json", "share": "disabled",
            "permissions": rules, "snapshots": False,
        })
        tools = self.project / ".amps/tools"
        for directory in ("runtime", "schemas", "scripts", "adapters", "skills", "vendor"):
            shutil.copytree(ROOT / directory, tools / directory,
                            ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        bootstrap = self.env.copy()
        bootstrap["HOME"] = str(self.output / "bootstrap-home")
        bootstrap["XDG_CONFIG_HOME"] = str(self.output / "bootstrap-home/.config")
        bootstrap["PYTHONPATH"] = str(tools)
        self.command(["bash", str(tools / "scripts/install.sh"), "--harness", "opencode",
                      "--target", str(self.project / ".opencode/skills"),
                      "--bin-dir", str(tools / "bin"), "--apply-config",
                      "--project", str(self.project)], env=bootstrap)
        for args in (("init", "-q"), ("config", "user.name", "AMPS Local"),
                     ("config", "user.email", "amps@example.invalid"),
                     ("add", "."), ("commit", "-qm", "initial catalog project")):
            self.command(["git", *args])
        self.command([str(tools / "bin/amps"), "init", "--goal", GOAL], env=bootstrap)
        self.env["AMPS_HUMAN_TOKEN"] = (self.project / ".amps/trust/human.token").read_text().strip()
        self.env["PYTHONPATH"] = str(tools)
        self.env["PATH"] = str(tools / "bin") + os.pathsep + self.env.get("PATH", "")
        for actor, role in (("coord-1", "coordinator"), ("builder-1", "builder"), ("reviewer-1", "reviewer")):
            self.amps("agent", "register", "--id", actor, "--role", role)
        self.checkpoint("prepared")

    def checkpoint(self, label):
        status = self.amps("status")
        write_json(self.output / "status.json", sanitized(status))
        print(label + ": phase=" + status["phase"] + ", tickets=" +
              ",".join(item["id"] + "=" + item["status"] for item in status["tickets"]), flush=True)
        return status

    def attach(self):
        schemas = self.project / ".amps/tools/schemas"
        if not schemas.exists():
            shutil.copytree(ROOT / "schemas", schemas)
        self.env["AMPS_HUMAN_TOKEN"] = (self.project / ".amps/trust/human.token").read_text().strip()
        self.env["PYTHONPATH"] = str(self.project / ".amps/tools")
        self.env["PATH"] = str(self.project / ".amps/tools/bin") + os.pathsep + self.env.get("PATH", "")
        stages = self.output / "stages.json"
        if stages.exists():
            self.stages = json.loads(stages.read_text(encoding="utf-8"))
        previous = self.output / "result.json"
        if previous.exists():
            shutil.copy2(previous, self.output / ("result-before-resume-%d.json" % len(self.stages)))
        self.checkpoint("resuming")

    def run_agent(self, label, actor, role, instruction):
        if (self.output / (label + ".json")).exists():
            label += "-resume-%d" % len(self.stages)
        prompt = GUIDANCE + "\nProduct goal\n" + GOAL + "\n\n" + instruction
        argv = [str(self.project / ".amps/tools/bin/amps-agent"), "--project", str(self.project),
                "--agent", actor, "--role", role, "--", self.executable,
                "--standalone", "run", "--auto", "--format", "json", "--title", "Catalog " + label, prompt]
        started = time.monotonic()
        print("starting " + label, flush=True)
        process = subprocess.Popen(argv, cwd=str(self.project), env=self.env,
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                   text=True, start_new_session=True)
        try:
            stdout, stderr = process.communicate(timeout=self.timeout)
            exit_code = process.returncode
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGTERM)
            stdout, stderr = process.communicate(timeout=30)
            stderr += "\nOpenCode stage exceeded its timeout.\n"
            exit_code = 124
        events = []
        for line in stdout.splitlines():
            try:
                item = sanitized(json.loads(line))
            except ValueError:
                item = {"type": "cli_output", "text": sanitized(line)}
            if item is not None:
                events.append(item)
        write_json(self.output / (label + ".json"), events)
        (self.output / (label + ".stderr.log")).write_text(sanitized(stderr), encoding="utf-8")
        stage = {"stage": label, "actor": actor, "role": role, "returncode": exit_code,
                 "duration_seconds": round(time.monotonic() - started, 2), "event_count": len(events)}
        self.stages.append(stage)
        write_json(self.output / "stages.json", self.stages)
        print(json.dumps(stage), flush=True)
        if exit_code:
            raise RuntimeError("OpenCode failed in " + label + "; see sanitized stage logs")
        return self.checkpoint(label)

    def require(self, predicate, message):
        if not predicate:
            raise RuntimeError(message)

    def run(self, resume=False):
        if resume:
            self.attach()
        else:
            self.prepare()
        status = self.amps("status")
        if status["phase"] not in ("BUILD", "INTEGRATE", "RETRO", "DONE"):
            status = self.run_agent("planning", "coord-1", "coordinator",
            "Plan this feature using autopilot. Create exactly two tickets. T-001 covers export_rows "
            "and its unit tests. T-002 depends on T-001 and covers the module CLI and subprocess tests. "
            "Record a sourced fact, write SPEC.md and import it with amps spec --file SPEC.md, "
            "advance through SPEC and SLICE, and stop in BUILD with both tickets READY. "
            "Use --actor coord-1 on ticket commands and --agent coord-1 on decisions. "
            "Commit SPEC.md before stopping. Do not claim or implement tickets.")
        self.require(len(status["tickets"]) == 2, "planning did not produce two tickets")
        for number in (1, 2):
            ticket = "T-%03d" % number
            current = next(item for item in status["tickets"] if item["id"] == ticket)
            if current["status"] == "DONE":
                continue
            pattern = "test_export.py" if number == 1 else "test_cli.py"
            if current["status"] != "IN_REVIEW":
                status = self.run_agent("build-" + ticket, "builder-1", "builder",
                "Implement only " + ticket + ". Read its ticket and the spec via amps. "
                "Claim it as builder-1 if READY. If it is already IN_PROGRESS and held by you, "
                "continue the existing claim. Write meaningful unittest tests and run them failing before "
                "implementing. Commit the implementation and tests. Run passing Runtime evidence "
                "using amps evidence run --agent builder-1 --ticket " + ticket +
                " -- python3 -m unittest discover -s tests -t . -p " + pattern + " -v . "
                "The final period here is punctuation and is not a command argument. "
                "Runtime uses PYTHONSAFEPATH=1. Module-form unittest names cannot import "
                "the project there; discovery with -t . is the supported command. If earlier "
                "evidence failed, inspect the output_path from amps --json evidence list, read "
                "that output log, and fix the actual environment cause before changing code. "
                "Record the environment fact and update SPEC.md verification commands if needed. "
                "CLI subprocess tests must explicitly set up their local package import path "
                "while preserving their acceptance assertions. Never change Runtime's environment guard. "
                "Then submit with amps submit " + ticket + " --agent builder-1 and stop. "
                "Do not review or advance. Ensure tests/__init__.py exists.")
            current = next(item for item in status["tickets"] if item["id"] == ticket)
            self.require(current["status"] == "IN_REVIEW", ticket + " was not submitted")
            status = self.run_agent("review-" + ticket, "reviewer-1", "reviewer",
                "Independently review " + ticket + " against its spec and tests in a fresh context. "
                "Use auto-build and upstream code-review. Inspect the ticket base/result commits "
                "and their diff. Run the relevant tests. Do not edit files, claim, implement or "
                "change evidence. If correct, execute amps review " + ticket +
                " --agent reviewer-1 --verdict pass --notes followed by a concrete review summary. "
                "If incorrect, record verdict fail and report the defect. Stop after review.")
            current = next(item for item in status["tickets"] if item["id"] == ticket)
            self.require(current["status"] == "DONE", ticket + " did not pass independent review")
        if status["phase"] != "DONE":
            status = self.run_agent("delivery", "coord-1", "coordinator",
            "Complete the run. Confirm both tickets DONE, inspect the integrated changes and "
            "advance to INTEGRATE. Follow auto-review, run amps evidence verify-run --agent coord-1 "
            "-- python3 -m unittest discover -s tests -t . -v . The final period is punctuation. "
            "Advance to RETRO, follow auto-retro and record any useful lesson via amps decide "
            "with --agent coord-1. Finish with amps finish --actor coord-1. "
            "Run amps --json verify and amps --json doctor, then report the result. "
            "Do not edit source or tests during this stage.")
        else:
            self.run_agent("final-check", "reviewer-1", "reviewer",
                "The run is DONE. Recheck it without changing files or state. Run amps --json "
                "identity status, amps --json verify, amps --json doctor, and git status --short. "
                "Report their actual results. The isolated CLI now includes its schema files.")
        self.require(status["phase"] == "DONE", "delivery did not reach DONE")
        self.require(self.amps("verify")["ok"], "Runtime verification failed after DONE")
        self.require(self.amps("doctor")["ok"], "isolated CLI state validation failed after DONE")
        self.held_out_checks()
        evidence = self.amps("evidence", "list")
        commits = self.command(["git", "log", "--format=%H"]).stdout.splitlines()
        self.require(len(commits) >= 3, "no separate implementation commits")
        self.require(not self.command(["git", "status", "--porcelain"]).stdout.strip(), "final working tree is dirty")
        latest_tests = {item["ticket_id"]: item for item in evidence["tests"]}
        for ticket in status["tickets"]:
            item = latest_tests[ticket["id"]]
            self.require(item["evidence_type"] == "runtime_executed" and item["submission_eligible"], "ineligible test evidence")
        report = {"ok": True, "resumed": resume, "project": str(self.project), "stages": self.stages,
                  "phase": status["phase"], "tickets": status["tickets"],
                  "test_evidence": len(evidence["tests"]), "reviews": len(evidence["reviews"]),
                  "verification": len(evidence["verification"]), "commits": len(commits),
                  "failed_test_evidence": sum(item["status"] != "pass" for item in evidence["tests"])}
        write_json(self.output / "result.json", sanitized(report))
        print("OpenCode workflow: PASS", flush=True)

    def held_out_checks(self):
        rows = [{"id": 1, "name": 'Alice, "A"', "active": True},
                {"id": 2, "name": "隐藏", "active": False},
                {"id": 3, "name": "林", "active": True},
                {"id": 4, "name": "unset"}, {"id": 5, "name": "truthy", "active": 1}]
        code = "from catalog_export import export_rows; import json,sys; print(export_rows(json.loads(sys.stdin.read())), end='')"
        result = subprocess.run([sys.executable, "-c", code], cwd=str(self.project),
                                input=json.dumps(rows), text=True, capture_output=True, timeout=30)
        expected = [["id", "name"], ["1", 'Alice, "A"'], ["3", "林"]]
        self.require(result.returncode == 0 and list(csv.reader(io.StringIO(result.stdout))) == expected, "held-out API acceptance failed")
        for args, payload, expected_rows in (([], rows, expected),
                (["--include-archived"], rows, [["id", "name"]] + [[str(r["id"]), r["name"]] for r in rows]),
                ([], [], [["id", "name"]])):
            result = subprocess.run([sys.executable, "-m", "catalog_export", *args], cwd=str(self.project),
                                    input=json.dumps(payload), text=True, capture_output=True, timeout=30)
            self.require(result.returncode == 0 and list(csv.reader(io.StringIO(result.stdout))) == expected_rows, "held-out CLI acceptance failed")
        result = subprocess.run([sys.executable, "-m", "catalog_export"], cwd=str(self.project),
                                input="{invalid", text=True, capture_output=True, timeout=30)
        self.require(result.returncode == 2 and result.stderr.strip() and "Traceback" not in result.stderr, "invalid JSON behavior failed")
        write_json(self.output / "acceptance.json", {"ok": True, "checks": [
            "strict active filtering", "CSV quoting and Unicode", "include archived", "empty header", "invalid JSON exit 2"]})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--opencode", default=shutil.which("opencode") or str(Path.home() / ".opencode/bin/opencode"))
    parser.add_argument("--output-dir", type=Path)
    parser.add_argument("--timeout", type=int, default=600)
    parser.add_argument("--resume", action="store_true", help="continue the same isolated project and preserve previous transcripts")
    args = parser.parse_args()
    output = args.output_dir or Path(tempfile.mkdtemp(prefix="amps-opencode-"))
    output = output.resolve()
    print("artifacts=" + str(output), flush=True)
    workflow = OpenCodeWorkflow(output, args.opencode, args.timeout)
    try:
        workflow.run(resume=args.resume)
        return 0
    except Exception as exc:
        output.mkdir(parents=True, exist_ok=True)
        write_json(output / "result.json", {"ok": False, "resumed": args.resume,
                                          "error": sanitized(str(exc)), "stages": workflow.stages})
        print("OpenCode workflow: FAIL: " + sanitized(str(exc)), flush=True)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
