"""Offline tests for the bounded SymPy helper interpreter (no database, no model, no fixtures).

Der Pilot laeuft im Hermes-Env, dem `sympy` fehlt. Diese Tests sichern ab, dass der Helfer
einen eigenen, entscheidungsfaehigen Interpreter bekommt und bei Fehlkonfiguration
fail-closed bleibt, statt still `inconclusive` zu liefern.
"""
import os
import shutil
import unittest
from unittest import mock

from sciencepdf.knowledge.core.pilot52 import HELPER_ENV, helper_python, polynomial

IDENTITY = '(x+1)^2 = x^2 + 2*x + 1'
COUNTEREXAMPLE = '(x+1)^2 = x^2 + 1'


class HelperInterpreterTests(unittest.TestCase):
    def test_explicit_setting_wins(self):
        with mock.patch.dict(os.environ, {HELPER_ENV: '/custom/python'}):
            self.assertEqual(helper_python(), ['/custom/python'])

    def test_default_is_an_executable_selector(self):
        with mock.patch.dict(os.environ, {HELPER_ENV: ''}):
            argv = helper_python()
        self.assertTrue(argv and all(isinstance(part, str) and part for part in argv))
        self.assertEqual(len(argv), 2 if argv[0] == 'py' else 1)

    def test_unknown_interpreter_fails_closed(self):
        with mock.patch.dict(os.environ, {HELPER_ENV: 'definitely-not-a-python'}):
            result = polynomial(IDENTITY)
        self.assertEqual(result, {'status': 'error',
                                  'message': 'Bounded polynomial checker unavailable'})

    def test_decision_uses_a_sympy_capable_interpreter(self):
        if os.name != 'nt' or shutil.which('py') is None:
            self.skipTest('kein py-Launcher (Linux/CI): Helfer faellt auf den laufenden Interpreter zurueck')
        with mock.patch.dict(os.environ, {HELPER_ENV: ''}):
            self.assertEqual(polynomial(IDENTITY)['check']['status'], 'equivalent')
            self.assertEqual(polynomial(COUNTEREXAMPLE)['check']['status'], 'not_identity')

    def test_bounds_are_enforced(self):
        for value in ('', 'x' * 141, None, 7):
            with self.assertRaises(ValueError):
                polynomial(value)


if __name__ == '__main__':
    unittest.main()
