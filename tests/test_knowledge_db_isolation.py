"""Guard-Tests: die Testsuite darf die produktive Wissensdatenbank nie veraendern.

Die Produktionsdatei ``knowledge-work/wilf-alpha.sqlite`` ist Bestandsdatum. Sie wird
hier ausschliesslich lesend geoeffnet (``mode=ro`` + ``PRAGMA query_only``), damit die
Beweisfuehrung selbst keinen Schreibzugriff erzeugt.
"""
import ast
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
TESTS = ROOT / 'tests'
HELPER = TESTS / 'support_knowledge_db.py'

try:  # Lauf ueber ``-m unittest`` (Projektwurzel in sys.path)
    from tests import support_knowledge_db as support
except ImportError:  # Lauf ueber ``unittest discover -s tests`` (tests/ in sys.path)
    import support_knowledge_db as support

# Dateien, die die Produktionsdatei benennen duerfen (nur der Helper und dieser Waechter).
ALLOWLIST = frozenset({'support_knowledge_db.py', 'test_knowledge_db_isolation.py'})
DB_NAME = 'wilf-alpha.sqlite'
DB_STEM = 'wilf-alpha'
MUTATORS = frozenset({'remove', 'unlink', 'rmtree', 'copy', 'copy2', 'copyfile',
                      'move', 'rename', 'replace'})
RETRIEVAL_MODULE = TESTS / 'test_retrieval51.py'
ALLOW_MISSING_DB_ENV = 'SPDF_ALLOW_MISSING_DB'


def _require_production(test):
    """Fehlschlagen, wenn der Isolationsnachweis nicht gefuehrt werden kann.

    Ein fehlendes Bestandsdatum darf den Guard nicht stillschweigend entschaerfen:
    Default ist Fail. Nur fuer fremde Checkouts ohne Bestandsdaten erlaubt
    SPDF_ALLOW_MISSING_DB=1 ein Skip.
    """
    if support.PRODUCTION.is_file():
        return
    if os.environ.get(ALLOW_MISSING_DB_ENV) == '1':
        test.skipTest(f'Produktionsdatenbank fehlt ({support.PRODUCTION}), '
                      f'{ALLOW_MISSING_DB_ENV}=1 gesetzt')
    test.fail(f'Produktionsdatenbank fehlt: {support.PRODUCTION} - Isolationsnachweis nicht '
              f'erbracht (Skippen nur mit {ALLOW_MISSING_DB_ENV}=1)')


def _expected_retrieval_tests(path=RETRIEVAL_MODULE):
    """test_*-Methoden der TestCase-Klassen aus tests/test_retrieval51.py (per AST)."""
    tree = ast.parse(Path(path).read_text(encoding='utf-8'), filename=str(path))
    names = []
    for node in tree.body:
        if not isinstance(node, ast.ClassDef):
            continue
        bases = {_dotted(base) or '' for base in node.bases}
        if not any(base.split('.')[-1] == 'TestCase' for base in bases):
            continue
        names.extend(item.name for item in node.body
                     if isinstance(item, ast.FunctionDef) and item.name.startswith('test_'))
    return names


class TestCopyIsolation(unittest.TestCase):
    """(a) Die Kopie traegt denselben Inhalt und laesst die Quelle unberuehrt."""

    def test_copy_preserves_content_and_leaves_source_untouched(self):
        _require_production(self)
        before_files = support.file_state(support.PRODUCTION)
        before_digest = support.content_digest(support.PRODUCTION)

        copy = support.copy_to_temp()
        self.addCleanup(shutil.rmtree, copy.parent, True)
        self.assertNotEqual(copy.resolve(), support.PRODUCTION.resolve())
        self.assertTrue(copy.is_file(), 'Kopie fehlt')
        self.assertEqual(support.content_digest(copy), before_digest,
                         'Kopie weicht inhaltlich von der Quelle ab (WAL-Inhalt fehlt?)')

        # Die Kopie ist eine echte, schreibbare Datenbank - nur sie wird veraendert.
        conn = sqlite3.connect(copy)
        try:
            conn.execute("INSERT INTO versions(doc,version,run,pdf,inventory) "
                         "VALUES('guard-sentinel','v0','run','pdf','{}')")
            conn.commit()
        finally:
            conn.close()
        self.assertNotEqual(support.content_digest(copy), before_digest,
                            'Schreiben in die Kopie blieb wirkungslos - Kopie ist keine echte DB')

        after_files = support.file_state(support.PRODUCTION)
        after_digest = support.content_digest(support.PRODUCTION)
        ok, diff = support.unchanged(before_files, after_files)
        self.assertTrue(ok, 'Produktionsdatei wurde durch die Kopie veraendert:\n' + '\n'.join(diff))
        self.assertEqual(after_digest, before_digest, 'Inhalts-Digest der Produktionsdatei hat sich geaendert')

    def test_copy_to_temp_rejects_dest_outside_tempdir(self):
        _require_production(self)
        outside = ROOT / 'knowledge-work'
        with self.assertRaises(ValueError):
            support.copy_to_temp(outside)
        self.assertEqual(sorted(p.name for p in outside.glob('knowledge-db-*')), [],
                         'copy_to_temp hat trotz ValueError ein Verzeichnis im Projekt angelegt')


class TestRetrievalIsolation(unittest.TestCase):
    """(b) Ein echter Lauf von test_retrieval51 laesst die Produktionsdatei unveraendert."""

    def test_retrieval_tests_do_not_touch_production_db(self):
        _require_production(self)
        before_files = support.file_state(support.PRODUCTION)
        before_digest = support.content_digest(support.PRODUCTION)

        expected = _expected_retrieval_tests()
        self.assertTrue(expected, f'keine test_*-Methoden in {RETRIEVAL_MODULE.name} gefunden')
        proc = subprocess.run(
            [sys.executable, '-X', 'utf8', '-B', '-m', 'unittest', '-v', 'tests.test_retrieval51'],
            cwd=str(ROOT), capture_output=True, text=True, timeout=600)
        output = (proc.stdout or '') + (proc.stderr or '')

        after_files = support.file_state(support.PRODUCTION)
        after_digest = support.content_digest(support.PRODUCTION)
        ok, diff = support.unchanged(before_files, after_files)
        self.assertTrue(ok, 'test_retrieval51 hat die Produktionsdatei angefasst:\n'
                            + '\n'.join(diff) + '\n\n' + output[-2000:])
        self.assertEqual(after_digest, before_digest,
                         'Inhalts-Digest der Produktionsdatei hat sich geaendert:\n' + output[-2000:])
        # Der Subprozess muss jede gefundene Testmethode wirklich ausgefuehrt haben.
        self.assertEqual(proc.returncode, 0, 'test_retrieval51 ist nicht gruen:\n' + output[-3000:])
        self.assertIn(f'Ran {len(expected)} tests', output,
                      f'Subprozess hat nicht {len(expected)} Tests ausgefuehrt '
                      f'(aus {RETRIEVAL_MODULE.name} ermittelt: {expected}):\n' + output[-3000:])
        skipped = [line for line in output.splitlines() if 'skipped' in line.lower()]
        self.assertEqual(skipped, [], 'Subprozess hat Tests uebersprungen:\n' + output[-3000:])
        normalized = re.sub(r'\s+', ' ', output)
        for name in expected:
            self.assertRegex(normalized, rf'{re.escape(name)} \([^)]*\) \.\.\. ok',
                             f'{name} wurde nicht als "ok" gemeldet:\n' + output[-3000:])
        self.assertIn('OK', output, 'Subprozess meldet kein OK:\n' + output[-3000:])


class TestGuardFailClosed(unittest.TestCase):
    """(P1) Fehlt das Bestandsdatum, schlaegt der Guard fehl statt still zu skippen."""

    def test_missing_production_db_fails_by_default(self):
        missing = Path(tempfile.gettempdir()) / 'spdf-guard-missing-db' / 'wilf-alpha.sqlite'
        self.assertFalse(missing.exists(), f'Testpfad existiert unerwartet: {missing}')
        probe = unittest.TestCase()
        with mock.patch.object(support, 'PRODUCTION', missing):
            with self.assertRaises(AssertionError) as ctx:
                _require_production(probe)
            self.assertIn('Isolationsnachweis nicht erbracht', str(ctx.exception))
            with mock.patch.dict(os.environ, {ALLOW_MISSING_DB_ENV: '1'}):
                with self.assertRaises(unittest.SkipTest):
                    _require_production(probe)
        _require_production(probe)  # echte Produktionsdatei vorhanden -> keine Ausnahme


class TestStaticGuards(unittest.TestCase):
    """(c)/(d) Statische Waechter gegen kuenftige Schreibpfade."""

    def test_no_test_module_opens_production_db_without_path(self):
        self.assertTrue(TESTS.is_dir(), f'tests/ fehlt: {TESTS}')
        problems = scan_test_sources(sorted(TESTS.rglob('*.py')))
        self.assertEqual(problems, [], 'Isolationsverstoss:\n' + '\n'.join(problems))

    def test_scanner_detects_synthetic_violations(self):
        _require_production(self)
        before = support.file_state(support.PRODUCTION)
        workdir = Path(tempfile.mkdtemp(prefix='guard-scan-'))
        self.addCleanup(shutil.rmtree, workdir, True)
        samples = {
            'bad_empty.py': 'from sciencepdf.knowledge.core import Knowledge\nk = Knowledge()\n',
            'bad_default.py': 'from sciencepdf.knowledge.core import Knowledge\nk = Knowledge(K.DB)\n',
            'bad_kwarg.py': 'from sciencepdf.knowledge.core import Knowledge\nk = Knowledge(path=K.DB)\n',
            'bad_connect.py': ('import sqlite3\nfrom tests import support_knowledge_db as support\n'
                               'c = sqlite3.connect(support.PRODUCTION)\n'),
            'bad_composed.py': "P = 'knowledge-work/' + 'wilf-' + 'alpha.sqlite'\n",
            'good_control.py': ('from sciencepdf.knowledge.core import Knowledge\n'
                                'from tests import support_knowledge_db as support\n'
                                'k = Knowledge(support.copy_to_temp())\n'),
        }
        for name, text in samples.items():
            (workdir / name).write_text(text, encoding='utf-8')

        findings = scan_test_sources(sorted(workdir.glob('*.py')), allowlist=frozenset())
        report = '\n'.join(findings)
        for name in ('bad_empty.py', 'bad_default.py', 'bad_kwarg.py',
                     'bad_connect.py', 'bad_composed.py'):
            self.assertIn(name, report, f'Synthetischer Verstoss nicht erkannt: {name}\n{report}')
        self.assertNotIn('good_control.py', report,
                         'False Positive beim sauberen Kontrollmodul:\n' + report)
        self.assertEqual(support.file_state(support.PRODUCTION), before,
                         'Scanner hat die Produktionsdatei beruehrt')

    def test_production_db_is_only_opened_read_only(self):
        self.assertTrue(HELPER.is_file(), f'Helper fehlt: {HELPER}')
        src = HELPER.read_text(encoding='utf-8')

        self.assertIn('mode=ro', src, 'Helper oeffnet die Quelle nicht mit mode=ro')
        self.assertRegex(src, r'query_only\s*=\s*ON', 'Helper setzt PRAGMA query_only nicht')
        self.assertFalse(re.search(r'connect\s*\(\s*PRODUCTION', src),
                         'Helper verbindet direkt auf PRODUCTION ohne ro-Modus')
        lowered = src.lower()
        for keyword in ('vacuum', 'pragma user_version', 'attach database', 'drop table'):
            self.assertNotIn(keyword, lowered, f'Helper enthaelt verbotenes SQL: {keyword}')

        tree = ast.parse(src, filename=str(HELPER))
        self.assertFalse([n for n in ast.walk(tree) if isinstance(n, ast.Call)
                          and isinstance(n.func, ast.Attribute) and n.func.attr == 'executescript'],
                         'Helper fuehrt executescript aus - das ist der Schreibpfad von Knowledge()')
        connects = [n for n in ast.walk(tree) if isinstance(n, ast.Call) and _is_sqlite_connect(n)]
        self.assertTrue(connects, 'Helper enthaelt keinen sqlite3.connect-Aufruf')
        self.assertTrue(any('_ro_uri' in (ast.get_source_segment(src, c) or '') for c in connects),
                        'kein sqlite3.connect ueber die ro-URI gefunden')
        for call in connects:
            segment = ast.get_source_segment(src, call) or ''
            self.assertNotIn('PRODUCTION', segment, 'sqlite3.connect auf PRODUCTION: ' + segment)
            self.assertTrue('_ro_uri' in segment or 'target' in segment,
                            'sqlite3.connect weder read-only noch auf die Kopie: ' + segment)


def _callee_name(node):
    func = node.func
    if isinstance(func, ast.Attribute):
        return func.attr
    if isinstance(func, ast.Name):
        return func.id
    return None


def _dotted(node):
    """Name/Attribut-Kette als 'a.b.c' (sonst None)."""
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        base = _dotted(node.value)
        return f'{base}.{node.attr}' if base else node.attr
    return None


def _is_sqlite_connect(node):
    func = node.func
    return ((isinstance(func, ast.Attribute) and func.attr == 'connect'
             and isinstance(func.value, ast.Name) and func.value.id == 'sqlite3')
            or (isinstance(func, ast.Name) and func.id == 'connect'))


def _static_string(node):
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left, right = _static_string(node.left), _static_string(node.right)
        if left is not None and right is not None:
            return left + right
    return None


def _const_strings(tree):
    """Alle statisch bekannten String-Werte: Literale und '+'-Verkettungen von Literalen."""
    for node in ast.walk(tree):
        value = _static_string(node)
        if value is not None:
            yield node.lineno, value


def _mentions_db(text):
    return (DB_NAME in text or DB_STEM in text or 'PRODUCTION' in text
            or re.search(r'\.DB\b', text) is not None)


TEMP_FACTORIES = frozenset({'copy_to_temp', 'mkdtemp', 'mkstemp', 'TemporaryDirectory',
                            'NamedTemporaryFile', 'TemporaryFile'})
TEMP_WRAPPERS = frozenset({'str', 'Path', 'fspath'})


def _temp_names(tree):
    """Namen, die auf ein temp-Verzeichnis/-Datei zeigen (copy_to_temp, mkdtemp, .parent, /name)."""
    names = set()
    for _ in range(4):  # Fixpunkt fuer Ketten wie tmp -> home -> home/'x.sqlite'
        for node in ast.walk(tree):
            if not isinstance(node, ast.Assign):
                continue
            value = node.value
            if not (_is_temp_path(value, names) or _derives_from_temp(value, names)):
                continue
            for target in node.targets:
                dotted = _dotted(target)
                if dotted:
                    names.add(dotted)
    return names


def _derives_from_temp(node, temps):
    if isinstance(node, ast.Call) and _callee_name(node) in TEMP_FACTORIES:
        return True
    if isinstance(node, ast.Attribute) and node.attr in {'parent', 'name'}:
        return _is_temp_path(node.value, temps)
    return False


def _is_memory_db(node):
    """':memory:' und 'file::memory:' sind fluechtige DBs - kein Bestandsdatum, kein Verstoss."""
    return (isinstance(node, ast.Constant) and isinstance(node.value, str)
            and (node.value == ':memory:' or node.value.startswith('file::memory:')))


def _is_temp_path(node, temps):
    """True, wenn der Ausdruck auf ein temp-Verzeichnis/-Datei zeigt (nie auf die Produktion)."""
    if _is_memory_db(node):
        return True
    expression = ast.unparse(node)
    if 'PRODUCTION' in expression:
        return False
    dotted = _dotted(node) or ''
    if dotted and dotted in temps:
        return True
    if isinstance(node, ast.Call):
        callee = _callee_name(node)
        if callee in TEMP_FACTORIES:
            return True
        if callee in TEMP_WRAPPERS and node.args:
            return _is_temp_path(node.args[0], temps)
        return False
    if isinstance(node, ast.Attribute) and node.attr in {'parent', 'name'}:
        return _is_temp_path(node.value, temps)
    if isinstance(node, ast.BinOp):
        return _is_temp_path(node.left, temps)  # workdir / 'x.sqlite'
    return 'tmp' in expression.lower()


def scan_test_sources(paths, allowlist=ALLOWLIST):
    """Statischer Isolation-Scan. Rueckgabe: Befunde als 'Datei:Zeile: Ausdruck'.

    Bewusste Grenzen - autoritativ ist der dynamische Vorher/Nachher-Vergleich von
    Datei-SHA256 und Inhalts-Digest (Test (a)/(b)); dieser Scan ist die Zusatzbarriere:
    * Alias-/Indirektionsformen des Konstruktors (KDB = Knowledge; KDB(), getattr(...),
      functools.partial) werden nicht verfolgt.
    * Dateisystem-Zugriffe ueber glob/listdir oder Pfadaufbau ohne literalen DB-Namen
      bleiben unsichtbar.
    * Die Allowlist ist dateinamensbasiert (Basename), nicht pfadbasiert.
    * Scope ist ausschliesslich tests/**/*.py, kein Produktionscode.
    * Heuristiken: 'tmp' als Namensbestandteil gilt als temp; ':memory:' und
      'file::memory:' gelten als fluechtig; zusammengesetzte Namen werden nur bei
      statisch verketteten Literalen erkannt.
    """
    findings = []
    for path in paths:
        path = Path(path)
        label = path.name
        try:
            label = path.relative_to(ROOT).as_posix()
        except ValueError:
            pass
        text = path.read_text(encoding='utf-8')
        try:
            tree = ast.parse(text, filename=str(path))
        except SyntaxError as exc:
            findings.append(f'{label}:{exc.lineno}: nicht parsebar: {exc.msg}')
            continue
        temps = _temp_names(tree)
        db_naming_allowed = allowlist is not None and path.name in allowlist

        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            callee = _callee_name(node)
            if callee == 'Knowledge':
                first = node.args[0] if node.args else None
                # Erlaubt: ausdruecklicher temp-Pfad (copy_to_temp() oder <temp>/'datei').
                # Befund: kein Argument, path=-Kwarg, Name/Attribut-Argument, DB-Bezug.
                statement = ast.unparse(node)
                ok = (len(node.args) == 1 and not node.keywords
                      and not isinstance(first, (ast.Name, ast.Attribute))
                      and _is_temp_path(first, temps)
                      and not re.search(r'(?i)(PRODUCTION|\.DB\b)', statement))
                if not ok:
                    findings.append(f'{label}:{node.lineno}: Knowledge(...) ohne temp-Pfad '
                                    f'(kein copy_to_temp()): {statement}')
            elif _is_sqlite_connect(node):
                arg = node.args[0] if node.args else None
                expression = ast.unparse(node)
                dotted = _dotted(arg) or ''
                risky = ('PRODUCTION' in dotted or dotted.split('.')[-1] in {'DB', 'PRODUCTION'}
                         or 'PRODUCTION' in expression)
                allowed = arg is not None and (
                    _is_temp_path(arg, temps)
                    or (isinstance(arg, ast.Call) and _callee_name(arg) == '_ro_uri')
                    or 'mode=ro' in expression)
                if risky or not allowed:
                    findings.append(f'{label}:{node.lineno}: sqlite3.connect ohne temp-/ro-Quelle: '
                                    f'{expression}')
            elif callee in MUTATORS and _mentions_db(ast.unparse(node)):
                findings.append(f'{label}:{node.lineno}: Dateioperation mit DB-Bezug: '
                                f'{ast.unparse(node)}')
            elif callee in {'execute', 'executescript'}:
                expression = ast.unparse(node)
                if re.search(r'(?i)\b(vacuum|attach)\b', expression) and _mentions_db(expression):
                    findings.append(f'{label}:{node.lineno}: VACUUM/ATTACH auf der DB: {expression}')

        if db_naming_allowed:
            continue
        for lineno, value in _const_strings(tree):
            if DB_STEM in value:
                findings.append(f'{label}:{lineno}: Referenz auf die Produktionsdatei '
                                f'({DB_NAME}) ausserhalb der Allowlist: {value!r}')
            elif re.search(r'(?i)\b(vacuum|attach)\b', value) and _mentions_db(value):
                findings.append(f'{label}:{lineno}: VACUUM/ATTACH auf der DB: {value!r}')
        for node in ast.walk(tree):
            dotted = _dotted(node) if isinstance(node, (ast.Attribute, ast.Name)) else None
            if dotted and dotted.split('.')[-1] == 'PRODUCTION':
                findings.append(f'{label}:{node.lineno}: Zugriff auf support.PRODUCTION '
                                f'ausserhalb der Allowlist: {dotted}')
    return findings


if __name__ == '__main__':
    unittest.main()
