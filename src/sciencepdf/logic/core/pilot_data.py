"""Zugriff auf die semantischen Pilotobjekte; die Daten liegen ausserhalb der Versionierung.

Die Objekte in ``pilot_objects.py`` sind das reproduzierbar gespeicherte Ergebnis einer
modellgestuetzten Analyse eines urheberrechtlich geschuetzten Buchabschnitts. Die Datei
ist deshalb in ``.gitignore`` ausgeschlossen und wird nicht mit dem Paket ausgeliefert.

Fehlt sie, bleibt das Paket importierbar: ``DATA_AVAILABLE`` ist dann False und die
Aufrufer melden die Luecke, statt bereits beim Import zu scheitern. Ein echter
Importfehler *innerhalb* von ``pilot_objects.py`` wird weiterhin durchgereicht.
"""
from __future__ import annotations

DATA_ERROR = None
try:  # nur die lokale, nicht versionierte Datendatei darf fehlen
    from .pilot_objects import OBJECTS
except ModuleNotFoundError as exc:
    if exc.name != f'{__package__}.pilot_objects':
        raise
    OBJECTS = ()
    DATA_ERROR = 'Pilotdaten fehlen: src/sciencepdf/logic/core/pilot_objects.py (nicht versioniert)'

DATA_AVAILABLE = bool(OBJECTS)
