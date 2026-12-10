"""Hermetische Tests der Ressourcen-Aufloesung (Poppler, WebUI).

Keine Fixtures, keine echten PDFs: die Pfade werden in temporaeren Verzeichnissen
angelegt, die Umgebung wird per ``patch.dict`` gesetzt.
"""
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from sciencepdf import paths
from sciencepdf.extraction.core import extract

CLEAN_ENV = {'SCIENCEPDF_PDFTOPPM': '', 'SCIENCEPDF_POPPLER_BIN': '',
             'SCIENCEPDF_WEBUI': ''}


def _env(**values):
    """Umgebung ohne die SCIENCEPDF-Variablen, dann die gewuenschten Werte."""
    base = {k: v for k, v in os.environ.items() if not k.startswith('SCIENCEPDF_')}
    base.update({k: v for k, v in values.items() if v})
    return base


class PopplerResolutionTest(unittest.TestCase):

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.binary = self.root / ('pdftoppm.exe' if os.name == 'nt' else 'pdftoppm')
        self.binary.write_bytes(b'fake')

    def test_env_file_wins_and_is_used_by_extraction(self):
        with mock.patch.dict(os.environ, _env(SCIENCEPDF_PDFTOPPM=str(self.binary)), clear=True):
            self.assertEqual(self.binary.resolve(), paths.poppler_binary())
            self.assertEqual(self.binary.resolve(), extract.resolve_tool('pdftoppm'))

    def test_env_directory_is_used_when_no_file_is_named(self):
        with mock.patch.dict(os.environ, _env(SCIENCEPDF_POPPLER_BIN=str(self.root)), clear=True):
            self.assertEqual(self.binary.resolve(), paths.poppler_binary())

    def test_explicit_but_missing_file_is_an_error(self):
        missing = self.root / 'gibtsnicht' / 'pdftoppm'
        with mock.patch.dict(os.environ, _env(SCIENCEPDF_PDFTOPPM=str(missing)), clear=True):
            with self.assertRaisesRegex(RuntimeError, 'SCIENCEPDF_PDFTOPPM'):
                paths.poppler_binary()
            with self.assertRaisesRegex(RuntimeError, 'SCIENCEPDF_PDFTOPPM'):
                extract.resolve_tool('pdftoppm')

    def test_directory_without_poppler_is_an_error(self):
        with mock.patch.dict(os.environ, _env(SCIENCEPDF_POPPLER_BIN=str(self.root)), clear=True):
            empty = self.root / 'leer'
            empty.mkdir()
            os.environ['SCIENCEPDF_POPPLER_BIN'] = str(empty)
            with self.assertRaisesRegex(RuntimeError, 'kein pdftoppm'):
                paths.poppler_binary()

    def test_override_argument_stays_strict(self):
        missing = self.root / 'fehlt.exe'
        with mock.patch.dict(os.environ, _env(), clear=True):
            with self.assertRaisesRegex(RuntimeError, 'existiert nicht'):
                extract.resolve_tool('pdftoppm', missing)

    def test_without_any_installation_there_is_a_clear_error(self):
        with mock.patch.dict(os.environ, _env(PATH=str(self.root)), clear=True):
            with mock.patch.object(paths, 'local_poppler', lambda: None):
                with mock.patch('shutil.which', lambda name: None):
                    self.assertIsNone(paths.poppler_binary())
                    with self.assertRaisesRegex(RuntimeError, 'nicht gefunden'):
                        extract.resolve_tool('pdftoppm')


class WebuiResolutionTest(unittest.TestCase):

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_env_override_is_used(self):
        webui = self.root / 'webui'
        (webui / 'assets').mkdir(parents=True)
        with mock.patch.dict(os.environ, _env(SCIENCEPDF_WEBUI=str(webui)), clear=True):
            self.assertEqual(webui.resolve(), paths.webui_dir())

    def test_checkout_is_found_from_the_package(self):
        with mock.patch.dict(os.environ, _env(), clear=True):
            root = paths.checkout_root()
            if root is None:
                self.fail('Checkout-Wurzel nicht gefunden')
            self.assertEqual(Path(__file__).resolve().parents[1], root)
            self.assertEqual(root / 'webui', paths.webui_dir())

    def test_missing_resources_do_not_fail_at_import(self):
        with mock.patch.dict(os.environ, _env(), clear=True):
            with mock.patch.object(paths, 'checkout_root', lambda: None):
                with mock.patch.object(paths, 'install_root', lambda: self.root):
                    self.assertEqual(self.root / 'webui', paths.webui_dir())
                    self.assertFalse(paths.webui_dir().exists())


if __name__ == '__main__':
    unittest.main()
