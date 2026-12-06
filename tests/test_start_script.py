"""Wrapper test for tests/Test-StartSciencePDF.ps1 (work package D, H3.2).

Runs the real PowerShell test suite once and asserts on its exit code and
per-case output. If no PowerShell executable is available the test is SKIPPED
with an explicit reason instead of silently passing.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
PS_TEST = PROJECT_ROOT / "tests" / "Test-StartSciencePDF.ps1"
EXPECTED_CASES = (
    "case-a", "case-b", "case-c", "case-d", "case-e",
    "case-f", "case-g", "case-g2", "case-i", "case-j",
    "case-k", "case-h",
)
TIMEOUT_SECONDS = 420


def find_powershell() -> str | None:
    for name in ("powershell.exe", "powershell", "pwsh.exe", "pwsh"):
        found = shutil.which(name)
        if found:
            return found
    return None


class StartSciencePdfScriptTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.powershell = find_powershell()
        if cls.powershell is None:
            raise unittest.SkipTest(
                "PowerShell nicht verfuegbar (powershell.exe/pwsh nicht im PATH) - "
                "Test-StartSciencePDF.ps1 kann nicht ausgefuehrt werden"
            )
        if not PS_TEST.is_file():
            raise unittest.SkipTest(f"Testskript fehlt: {PS_TEST}")
        env = dict(os.environ)
        env["PYTHONIOENCODING"] = "utf-8"
        cls.completed = subprocess.run(
            [
                cls.powershell,
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(PS_TEST),
            ],
            cwd=str(PROJECT_ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=TIMEOUT_SECONDS,
            env=env,
        )
        cls.output = (cls.completed.stdout or "") + (cls.completed.stderr or "")

    def test_script_reports_success(self) -> None:
        self.assertEqual(
            self.completed.returncode,
            0,
            msg=f"PowerShell-Testskript scheiterte (exit {self.completed.returncode}):\n{self.output[-4000:]}",
        )
        self.assertIn("ERGEBNIS: alle Testfaelle bestanden", self.output)

    def test_every_case_passed(self) -> None:
        for case in EXPECTED_CASES:
            with self.subTest(case=case):
                self.assertIn(f"PASS {case}", self.output, msg=f"{case} nicht als PASS gemeldet:\n{self.output[-4000:]}")
                self.assertNotIn(f"FAIL {case}", self.output, msg=f"{case} gemeldet als FAIL:\n{self.output[-4000:]}")
        self.assertNotIn("FAIL setup", self.output, msg=f"Fixture-Aufbau gescheitert:\n{self.output[-4000:]}")


if __name__ == "__main__":
    unittest.main(verbosity=2)
