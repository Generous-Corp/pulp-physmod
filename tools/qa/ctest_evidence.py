"""Match configured CTests to the JUnit produced by this QA invocation."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
from xml.etree import ElementTree


def silent_environment():
    return dict(os.environ, PULP_AUDIO_DEVICE="null", PULP_HEADLESS="1", PULP_TEST_OFFSCREEN="1")


def test_plan(build):
    data = json.loads(subprocess.check_output(
        ["ctest", "--test-dir", str(build), "--show-only=json-v1"],
        text=True, env=silent_environment(), timeout=60))
    plan = {}
    for case in data["tests"]:
        name = case["name"]
        if not name or name in plan or not case.get("command"):
            raise ValueError(f"Duplicate or missing CTest registration or command for {name!r}")
        if any(p["name"] == "DISABLED" and p["value"] for p in case.get("properties", [])):
            raise ValueError(f"Disabled CTest: {name}")
        plan[name] = case["command"]
    if not plan:
        raise ValueError("Empty CTest registration")
    return plan


def check_release_cases(plan, build, root):
    # A successful, but accidentally smaller, configured suite cannot qualify a release.
    expected = Path(__file__).with_name("release_ctests.txt").read_text().splitlines()
    if not expected or len(set(expected)) != len(expected) or set(expected) != set(plan):
        raise ValueError(f"Release CTest inventory changed: {sorted(set(expected) ^ set(plan))}")
    for name, command in plan.items():
        if name == "physmod-profile-schema":
            interpreter = Path(command[0])
            ok = (interpreter.is_file() and os.access(interpreter, os.X_OK)
                  and interpreter.name.startswith("python")
                  and command[1:] == [str(root / "tools/validate_profiles.py"), str(root / "profiles")])
        elif name.startswith("clap-dlopen-"):
            product = name.removeprefix("clap-dlopen-")
            binary = build / "CLAP" / f"{product}.clap/Contents/MacOS" / product
            load = f"import ctypes; ctypes.CDLL('{binary}'); print('OK')"
            shell = Path(command[0])
            ok = (shell.is_file() and os.access(shell, os.X_OK) and shell.name == "bash"
                  and command[1:] == ["-c", f'python3 -c "{load}"'])
        else:
            # Catch2 escapes commas to distinguish a literal name from multiple filters.
            ok = command == [str(build / "physmod-instrument-tests"), name.replace(",", r"\,")]
        if not ok:
            raise ValueError(f"Wrong CTest command for {name}")


def inspect_junit(data, plan):
    suite = ElementTree.fromstring(data)
    cases = suite.findall("testcase")
    names = [case.get("name") for case in cases]
    if (suite.tag != "testsuite" or suite.get("tests") != str(len(plan)) or not plan
            or len(cases) != len(plan) or set(names) != set(plan)
            or len(suite.findall(".//testcase")) != len(cases)
            or any(suite.get(tag, "0") != "0" for tag in ("disabled", "errors", "skipped", "failures"))
            or any(suite.find(".//" + tag) is not None for tag in ("failure", "error", "skipped", "disabled"))
            or any(case.get("status") != "run" for case in cases)):
        raise ValueError("CTest includes a missing, duplicate, disabled, skipped or failed case")
    return {"cases": sorted(names), "junit_sha256": hashlib.sha256(data).hexdigest(),
            "plan_sha256": hashlib.sha256(json.dumps(plan, sort_keys=True).encode()).hexdigest()}


def command(build, junit):
    return ["ctest", "--test-dir", str(build), "--output-on-failure", "--no-tests=error",
            "--output-junit", str(junit)]


def instrument_gate(build, root, evidence, run_gate):
    evidence.mkdir(parents=True, exist_ok=True)
    junit = Path(tempfile.mkdtemp(prefix="ctest-", dir=evidence)) / "tests.xml"
    result = {"name": "instrument-tests"}
    try:
        plan = test_plan(build)
        result = run_gate("instrument-tests", command(build, junit), root, env=silent_environment(),
                          timeout=900)
        result["junit"] = str(junit)
        if result["status"] == "pass":
            if junit.is_symlink():
                raise ValueError("CTest proof must be a fresh regular file")
            result.update(inspect_junit(junit.read_bytes(), plan))
    except (OSError, ValueError, KeyError, ElementTree.ParseError, subprocess.SubprocessError) as exc:
        result.update(status="fail", reason=str(exc))
    return result


def verify_instrument_gate(gate, build, root, evidence):
    junit = Path(gate.get("junit", ""))
    if (gate.get("status") != "pass" or type(gate.get("exit_code")) is not int or gate["exit_code"] != 0
            or gate.get("command") != command(build, junit) or junit.name != "tests.xml"
            or not junit.parent.name.startswith("ctest-") or junit.parent.parent != evidence
            or not junit.is_file() or junit.resolve() != junit):
        raise ValueError("Expected a passing CTest run with local JUnit evidence")
    plan = test_plan(build)
    check_release_cases(plan, build, root)
    proof = inspect_junit(junit.read_bytes(), plan)
    if any(gate.get(key) != value for key, value in proof.items()):
        raise ValueError("CTest results or registration changed after verification")
    return proof
