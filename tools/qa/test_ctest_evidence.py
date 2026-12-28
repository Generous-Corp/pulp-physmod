"""Failure controls for the real CTest zero-exit skip path and the saved receipt."""
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch
from xml.etree import ElementTree as ET

import ctest_evidence as proof
from physical_studio_qa import run_gate


class CTestEvidenceTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.build = self.root / "build"
        self.build.mkdir()
        self.evidence = self.root / "evidence"

    def run_ctest(self, extra=""):
        registrations = [f'add_test("test {i}" "{shutil.which("true")}")' for i in range(41)]
        (self.build / "CTestTestfile.cmake").write_text("\n".join([*registrations, extra, ""]))
        return proof.instrument_gate(self.build, self.root, self.evidence, run_gate)

    def test_skipped_ctest_exits_zero_and_fails_qa(self):
        gate = self.run_ctest('set_tests_properties("test 0" PROPERTIES SKIP_RETURN_CODE 0)')
        self.assertEqual(gate["exit_code"], 0)
        self.assertEqual(ET.parse(gate["junit"]).getroot().get("skipped"), "1")
        self.assertEqual(gate["status"], "fail")
        self.assertIn("skipped", gate["reason"])

    def test_disabled_or_missing_tests_fail_closed(self):
        gate = self.run_ctest('set_tests_properties("test 1" PROPERTIES DISABLED TRUE)')
        self.assertEqual(gate["status"], "fail")
        self.assertIn("Disabled", gate["reason"])
        with self.assertRaisesRegex(ValueError, "Empty"):
            with patch.object(proof.subprocess, "check_output", return_value='{"tests":[]}'):
                proof.test_plan(self.build)

    def test_fresh_run_and_changed_result(self):
        gate = self.run_ctest()
        self.assertEqual(gate["status"], "pass", gate)
        self.assertEqual(len(gate["cases"]), 41)
        self.assertNotEqual(self.run_ctest()["junit"], gate["junit"])

        def verify(value):
            return proof.verify_instrument_gate(value, self.build, self.root, self.evidence)

        # Forty-one green unrelated tests are not the release suite.
        with self.assertRaisesRegex(ValueError, "inventory"):
            verify(gate)
        with patch.object(proof, "check_release_cases"):
            self.assertEqual(verify(gate)["cases"], gate["cases"])
            for field, broken in (("cases", []), ("junit_sha256", "old"), ("plan_sha256", "old"),
                                  ("command", gate["command"][:-2]), ("exit_code", False)):
                with self.subTest(field=field), self.assertRaises(ValueError):
                    verify(dict(gate, **{field: broken}))
            with Path(gate["junit"]).open("a") as stream:
                stream.write("\n")
            with self.assertRaisesRegex(ValueError, "changed"):
                verify(gate)

    def test_case_inventory_and_per_case_errors_even_if_summary_is_green(self):
        suite = ET.Element("testsuite", tests="2", errors="0", failures="0", skipped="0")
        ET.SubElement(suite, "testcase", name="first", status="run")
        last = ET.SubElement(suite, "testcase", name="second", status="run")
        plan = {"first": [], "second": []}
        self.assertEqual(proof.inspect_junit(ET.tostring(suite), plan)["cases"], list(plan))
        for tag in ("skipped", "failure", "error", "disabled"):
            bad = ET.SubElement(last, tag)
            with self.subTest(tag=tag), self.assertRaises(ValueError):
                proof.inspect_junit(ET.tostring(suite), plan)
            last.remove(bad)
        for name, status in (("first", "run"), ("third", "run"), ("second", "notrun")):
            last.attrib.update(name=name, status=status)
            with self.subTest(name=name, status=status), self.assertRaises(ValueError):
                proof.inspect_junit(ET.tostring(suite), plan)


if __name__ == "__main__":
    unittest.main()
