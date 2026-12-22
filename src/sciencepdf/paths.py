"""Aufloesung gemeinsamer, nicht zum Python-Code gehoerender Ressourcen.

Zwei Dinge liegen ausserhalb des Pakets: die Poppler-Binaries und die
WebUI-Ressourcen (Assets, Bindings). Beide werden hier an genau einer Stelle
gesucht, statt in den Modulen hart verdrahtet zu sein:

  * Poppler: ``SCIENCEPDF_PDFTOPPM`` (Datei) -> ``SCIENCEPDF_POPPLER_BIN``
    (Verzeichnis) -> ``PATH`` -> projektlokale ``poppler-*``-Installation neben
    dem Checkout.
  * WebUI:   ``SCIENCEPDF_WEBUI`` -> installierte data-files (``sys.prefix``)
    -> Repo-Checkout.

Die Suche ist rein lesend und billig; sie laeuft beim Import der Module.
"""
from __future__ import annotations

import os
import shutil
import sysconfig
from pathlib import Path

POPPLER_FILE_ENV = 'SCIENCEPDF_PDFTOPPM'
POPPLER_DIR_ENV = 'SCIENCEPDF_POPPLER_BIN'
WEBUI_ENV = 'SCIENCEPDF_WEBUI'
CACHE_ENV = 'SCIENCEPDF_CACHE'
_POPPLER_NAMES = ('pdftoppm.exe', 'pdftoppm')


def checkout_root() -> Path | None:
    """Repo-Wurzel (``pyproject.toml`` + ``src/sciencepdf``) oder ``None``."""
    here = Path(__file__).resolve().parent
    for parent in [here, *here.parents]:
        if (parent / 'pyproject.toml').is_file() and (parent / 'src' / 'sciencepdf').is_dir():
            return parent
    return None


def install_root() -> Path:
    """Wurzel der Installation - dort landen die ``data-files`` eines Wheels."""
    paths = sysconfig.get_paths()
    return Path(paths.get('data') or paths['purelib'])


def _poppler_in(directory: Path) -> Path | None:
    for name in _POPPLER_NAMES:
        candidate = directory / name
        if candidate.is_file():
            return candidate.resolve()
    return None


def local_poppler() -> Path | None:
    """Projektlokale Installation (``<checkout>/poppler-*``, auch eine Ebene hoeher).

    Bewusst gesucht statt verdrahtet: der Verzeichnisname traegt die Version.
    """
    root = checkout_root()
    bases = [root, root.parent] if root else []
    for base in bases:
        for entry in sorted(base.glob('poppler-*')):
            if not entry.is_dir():
                continue
            for sub in ('Library/bin', 'bin'):
                found = _poppler_in(entry / sub)
                if found:
                    return found
    return None


def poppler_binary(*, required: bool = False) -> Path | None:
    """Pfad zu ``pdftoppm`` oder ``None``.

    Explizit gesetzte, aber unbrauchbare Pfade sind ein Fehler - wer die Variable
    setzt, will nicht stillschweigend auf eine andere Installation ausweichen.
    """
    explicit = os.environ.get(POPPLER_FILE_ENV)
    if explicit:
        path = Path(explicit).expanduser()
        if not path.is_file():
            raise RuntimeError('%s zeigt auf keine Datei: %s' % (POPPLER_FILE_ENV, explicit))
        return path.resolve()
    directory = os.environ.get(POPPLER_DIR_ENV)
    if directory:
        found = _poppler_in(Path(directory).expanduser())
        if not found:
            raise RuntimeError('%s enthaelt kein pdftoppm: %s' % (POPPLER_DIR_ENV, directory))
        return found
    on_path = shutil.which('pdftoppm')
    if on_path:
        return Path(on_path).resolve()
    found = local_poppler()
    if found or not required:
        return found
    raise RuntimeError('pdftoppm nicht gefunden; %s setzen oder Poppler installieren'
                       % POPPLER_FILE_ENV)


def webui_dir() -> Path:
    """Verzeichnis der WebUI-Ressourcen (``assets/``, ``bindings/``).

    Reihenfolge: ``SCIENCEPDF_WEBUI`` -> installierte data-files -> Checkout.
    Existiert nichts davon, wird der Installationspfad zurueckgegeben; der
    Aufrufer meldet dann konkret, was fehlt (kein Import-Zeit-Fehler).
    """
    override = os.environ.get(WEBUI_ENV)
    if override:
        return Path(override).expanduser().resolve()
    installed = install_root() / 'webui'
    if installed.is_dir():
        return installed
    root = checkout_root()
    if root and (root / 'webui').is_dir():
        return root / 'webui'
    return installed


def cache_dir() -> Path | None:
    """Gibt den projektlokalen Cache-Ordner zurueck: ``SCIENCEPDF_CACHE`` bevorzugt,
    sonst ``<Checkout>/.cache``; ``None`` ausserhalb eines Checkouts.

    Der Ordner liegt bewusst im Projektordner (gitignoriert) und wird zur
    Laufzeit aufgeloest; der Aufrufer legt ihn bei Bedarf an.
    """
    override = os.environ.get(CACHE_ENV)
    if override:
        return Path(override).expanduser().resolve()
    root = checkout_root()
    return (root / '.cache') if root else None
