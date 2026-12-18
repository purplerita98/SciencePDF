"""Static launch-route checks: no executable, listener, or API is contacted."""
import os
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[1]
SHELL = {'.bat', '.cmd', '.ps1', '.sh', '.vbs'}
SKIP = {'.git', '.venv', '__pycache__', 'artifacts', 'catalog-C'}
DIRECT = re.compile(r'\b(?:llama-server(?:\.exe)?|Start-PepperOCR\.cmd|Start-Qwen3-4B-Socratic\.cmd)\b', re.I)
LAUNCHER = re.compile(r'\bStart-(?:TextPilot|Pepper|Socratic)\.ps1\b', re.I)


class ServerLaunchRoutes(unittest.TestCase):
    def test_benchmark_runbooks_use_reuse_only(self):
        for name in ('BENCHMARK-REASONING-V5.2.md', 'BENCHMARK-SOCRATIC-8K.md',
                     'SCIENCEPDF-LOCAL-AGENTS-V5.2.md'):
            with self.subTest(runbook=name):
                text = (ROOT / 'archive' / 'docs' / name).read_text(encoding='utf-8-sig')
                blocks = re.findall(r'^```powershell\s*\n(.*?)^```', text, re.M | re.S)
                commands = [line for block in blocks for line in block.splitlines()
                            if line.strip() and not line.lstrip().startswith('#')]
                routes = [line for line in commands if LAUNCHER.search(line)]
                self.assertTrue(routes, 'missing guarded model preflight')
                self.assertFalse([line for line in commands if DIRECT.search(line)],
                                 'runbook invokes a direct model launcher')
                for line in routes:
                    self.assertRegex(line, r'(?i)(?:^|\s)-ReuseOnly(?:\s|$)')

    def test_shell_launchers_do_not_reference_legacy_model_cmds_or_binary(self):
        # Guard implementation owns the model launch. The measurement script
        # names the process in a read-only census; it launches Python, not llama.
        exempt = {Path('knowledge-work/v52/ServerStartGuard.ps1'),
                  Path('knowledge-work/v52/Measure-Reasoning.ps1'),
                  Path('tests/Test-ServerStartGuard.ps1')}
        violations = []
        for folder, dirs, files in os.walk(ROOT):
            dirs[:] = [d for d in dirs if d not in SKIP and not d.startswith('backup-')]
            for name in files:
                path = Path(folder) / name
                relative = path.relative_to(ROOT)
                if path.suffix.lower() not in SHELL or relative in exempt:
                    continue
                text = path.read_text(encoding='utf-8-sig', errors='replace')
                for lineno, line in enumerate(text.splitlines(), 1):
                    if not re.match(r'^\s*(?:#|::|@?rem\s)', line, re.I) and DIRECT.search(line):
                        violations.append(f'{relative}:{lineno}: {line.strip()}')
        self.assertFalse(violations, '\n'.join(violations))


if __name__ == '__main__':
    unittest.main()
