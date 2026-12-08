"""Testsitzung: lokale, nicht versionierte Arbeitsverzeichnisse gelten als optionale Fixtures.

``ui-work/``, ``v4-work/``, ``knowledge-work/``, ``benchmark_v32``, ``benchmark_v33`` und
``pepper_pilot/`` enthalten Extraktionslaeufe, Review-Kopien, Benchmark-Schnappschuesse und
die Produktionsdatenbank der lokalen Erhebung. Sie liegen bewusst nicht
in Git (.gitignore): grosse Renderings und Buchinhalte gehoeren nicht ins Repository.

Auf einem Arbeitsrechner mit diesen Laeufen pruefen die Tests den echten Bestand. Ohne sie
gibt es nichts zu pruefen - ein Fehlschlag waere eine falsche Aussage ueber den Code.
Deshalb werden betroffene Tests uebersprungen, mit dem fehlenden Verzeichnis als Grund.
Sind alle Verzeichnisse vorhanden, aendert sich nichts.
"""
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
LOCAL_ARTIFACTS = (
    'ui-work', 'v4-work', 'knowledge-work',
    'benchmark_v32', 'benchmark_v33', 'pepper_pilot',
)
# Module, deren Fixture nicht im eigenen Quelltext steht, sondern ueber einen Helfer
# (tests/support_knowledge_db.py) oder eine Importkette (test_h322_b_r2) hereinkommt.
IMPLICIT = frozenset({
    'test_knowledge', 'test_retrieval51', 'test_pilot52',
    'test_h322_b_r3', 'test_h322_b_r4', 'test_h322_blocker_journal',
    'test_v31', 'test_v32', 'test_v33', 'test_start_script',
})
MISSING = tuple(name for name in LOCAL_ARTIFACTS if not (ROOT / name).is_dir())
_SOURCES = {}


def _source(path):
    if path not in _SOURCES:
        _SOURCES[path] = Path(path).read_text(encoding='utf-8', errors='replace')
    return _SOURCES[path]


def pytest_collection_modifyitems(config, items):
    if not MISSING:
        return
    reason = 'lokale Fixtures fehlen: %s (nicht versioniert)' % ', '.join(MISSING)
    for item in items:
        if item.path.stem in IMPLICIT:
            item.add_marker(pytest.mark.skip(reason=reason))
            continue
        if any(name in _source(str(item.path)) for name in MISSING):
            item.add_marker(pytest.mark.skip(reason=reason))
