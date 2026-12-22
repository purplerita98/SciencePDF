"""Read-only projection of jobs and review copies, plus a separate label overlay."""
import copy
import hashlib
import json
import os
import re
import tempfile
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from sciencepdf import paths

from . import web

SHA = re.compile('[0-9a-f]{64}')
IDENT = re.compile('[0-9a-f]{32}')
PAGE_DIR = re.compile(r'p[0-9]{6,12}')
# Genau die Dateien, die `Library.entry` und `web._Run._snapshot` je Seite lesen.
PAGE_FILES = (('source', 'page.json'), ('draft', 'record.json'), ('draft', 'page.md'),
              ('source', 'page.png'), ('control', 'result.json'))
PAGE_SUFFIX = tuple('/'.join(parts) for parts in PAGE_FILES)
CACHE_SCHEMA = 1
# Windows-lstat kostet ~35 us; ab dieser Pfadmenge lohnt der Thread-Pool.
STAT_PARALLEL_MIN = 64
STAT_WORKERS = 8
_STAT_POOL = None
_STAT_POOL_LOCK = threading.Lock()
# Explicit project bibliography, tied to the imported byte versions, never filenames.
PROJECT_BOOKS = {
    '1478d1f63a15a69d84a25f1d91ddfa3c37299904eeeda543186f0a09372ab5a6':
        ('Logic and Structure', 'Dirk van Dalen'),  # quality-q1/EXTRACTION-QUALITY-Q1.md
    '94d1f5a7af0571d783e89a39b8996de4395d775a81383635b54c761fd37e9373':
        ('Basic Mathematics', 'Serge Lang'),  # quality-q2f/Q2F-FINAL.md
}


def stamp(path):
    """(mtime_ns, Groesse, Modus) oder None - Cache-Schluessel, nie Inhalt."""
    try:
        info = os.lstat(path)
    except OSError:
        return None
    return (info.st_mtime_ns, info.st_size, info.st_mode)


def _entry_stamp(entry):
    """Stempel eines scandir-Eintrags; Windows liefert die Stat-Daten gratis mit."""
    try:
        info = entry.stat(follow_symlinks=False)
    except OSError:
        return None
    return (info.st_mtime_ns, info.st_size, info.st_mode)


def _stat_pool():
    global _STAT_POOL
    if _STAT_POOL is None:
        with _STAT_POOL_LOCK:
            if _STAT_POOL is None:
                _STAT_POOL = ThreadPoolExecutor(max_workers=STAT_WORKERS, thread_name_prefix='sciencepdf-stat')
    return _STAT_POOL


def _stamp_chunk(paths_):
    return [stamp(path) for path in paths_]


def _stat_many(paths_):
    """Stempel fuer viele Pfade; grosse Mengen gestaffelt in Threads."""
    if len(paths_) < STAT_PARALLEL_MIN:
        return [stamp(path) for path in paths_]
    workers = min(STAT_WORKERS, max(2, len(paths_) // 48))
    size = (len(paths_) + workers - 1) // workers
    chunks = [paths_[start:start + size] for start in range(0, len(paths_), size)]
    try:
        return [item for part in _stat_pool().map(_stamp_chunk, chunks) for item in part]
    except RuntimeError:
        return [stamp(path) for path in paths_]  # Pool beim Interpreter-Ende nicht mehr nutzbar


def _plain(value):
    """Tupel -> Listen (fuer JSON); Dicts und Listen rekursiv."""
    if isinstance(value, tuple):
        return [_plain(item) for item in value]
    if isinstance(value, list):
        return [_plain(item) for item in value]
    if isinstance(value, dict):
        return {key: _plain(item) for key, item in value.items()}
    return value


def _tuplify(value):
    """Listen -> Tupel (Stempel aus dem Platten-Cache); Dict-Werte rekursiv."""
    if isinstance(value, (list, tuple)):
        return tuple(_tuplify(item) for item in value)
    if isinstance(value, dict):
        return {key: _tuplify(item) for key, item in value.items()}
    return value


def _run_layout(run, todo):
    """Geruest des Laufstempels; offene Seitendatei-Pfade landen in ``todo``.

    Scandir liefert die Stat-Daten der Eintraege (unter Windows) ohne eigenen
    Syscall; ``document.json`` und die Journalereignisse kosten daher keinen
    lstat. Nur die fuenf Artefaktdateien je Seite kommen als Pfad in ``todo``
    und werden gebatcht gestempelt. ``None``, wenn der Lauf nicht lesbar ist.
    """
    try:
        with os.scandir(run) as scan:
            entries = sorted(scan, key=lambda entry: entry.name)
    except OSError:
        return None
    # Ein Scandir auf den review-Ordner verraet, welche Seiten ueberhaupt ein
    # Journal haben (im echten Bestand 16 von 189) - der Rest spart den Fehlversuch.
    try:
        with os.scandir(os.path.join(run, 'review')) as scan:
            review_dirs = set()
            for item in scan:
                try:
                    if item.is_dir():
                        review_dirs.add(item.name)
                except OSError:
                    pass
    except OSError:
        review_dirs = set()
    doc, pages = None, []
    for entry in entries:
        name = entry.name
        if name == 'document.json':
            doc = (name, _entry_stamp(entry))
        elif PAGE_DIR.fullmatch(name):
            try:
                is_dir = entry.is_dir(follow_symlinks=False)
            except OSError:
                is_dir = False
            start, events = -1, None
            if is_dir:
                start = len(todo)
                for parts in PAGE_FILES:
                    todo.append(os.path.join(entry.path, *parts))
                if name in review_dirs:
                    try:
                        with os.scandir(os.path.join(run, 'review', name)) as scan:
                            events = tuple(sorted((item.name, _entry_stamp(item)) for item in scan))
                    except OSError:
                        events = None
            pages.append((name, is_dir, start, events))
    return doc, pages


def _assemble_run(layout, stats):
    """Laufstempel (Eintraege, {Seite: Seiteneintraege}) aus Layout + lstat-Ergebnissen."""
    doc, pages = layout
    items, page_map = [], {}
    if doc is not None:
        items.append(doc)
    for name, is_dir, start, events in pages:
        page_items = [(name, is_dir)]
        if is_dir:
            for offset, suffix in enumerate(PAGE_SUFFIX):
                page_items.append((name + '/' + suffix, stats[start + offset]))
            page_items.append((name + '/review', events))
            page_map[name] = tuple(page_items)
        items.extend(page_items)
    return tuple(items), page_map


def run_stamp(run):
    """Fingerabdruck aller Dateien, die die Bibliothek aus einem Lauf liest.

    Mtime/Groesse statt Inhalt: die Review-Artefakte sind unveraenderlich, das
    append-only Journal waechst nur durch neue Dateien im review-Ordner. Ein
    neues Seitenverzeichnis, ein hinzugekommenes oder ersetztes Artefakt oder
    ein neues Journalereignis aendert den Stempel und damit den Cache.
    Rueckgabe: (Laufstempel, {Seitenname: Seitenstempel}).
    """
    todo = []
    layout = _run_layout(run, todo)
    if layout is None:
        return None, {}
    return _assemble_run(layout, _stat_many(todo))


def valid(pattern, value):
    return isinstance(value, str) and pattern.fullmatch(value) is not None


def label(value):
    return ' '.join(value.split())[:240] if isinstance(value, str) else ''


def ranges(pages):
    result = []
    for n in sorted(set(pages)):
        if result and result[-1][1] + 1 == n:
            result[-1][1] = n
        else:
            result.append([n, n])
    return result


def read_json(path):
    if not web._plain(path):
        raise ValueError('Datei nicht verfügbar')
    value = json.loads(path.read_bytes())
    if not isinstance(value, dict):
        raise ValueError('Unerwartetes Datenformat')
    return value


def _read_pdf(path, sha):
    """(digest, meta, matches) einer PDF-Datei; digest None, wenn nicht lesbar.

    Gelesen und gehasht wird nur bei Bedarf (Dateistempel-Treffer im Aufrufer).
    Metadaten sind Hinweis, keine Identitaetsbindung: ein Metadatenfehler nach
    passendem Digest liefert weiterhin matches=True.
    """
    try:
        from pypdf import PdfReader
        with Path(path).open('rb') as stream:
            digest = hashlib.file_digest(stream, 'sha256').hexdigest()
            if digest != sha:
                return digest, {}, False
            stream.seek(0)
            try:
                pdf = PdfReader(stream, strict=False)
                meta = pdf.metadata or {}
                result = {'title': label(meta.get('/Title')), 'author': label(meta.get('/Author'))}
                if not all(result.values()) and pdf.xmp_metadata:
                    xmp = pdf.xmp_metadata
                    titles = xmp.dc_title or {}
                    result['title'] = result['title'] or label(titles.get('x-default') or next(iter(titles.values()), ''))
                    result['author'] = result['author'] or label(', '.join(xmp.dc_creator or []))
                return digest, result, True
            except Exception:
                return digest, {}, True  # Metadata is advisory, not an identity binding.
    except (ImportError, OSError, ValueError):
        return None, {}, False


def pdf_labels(path, sha):
    digest, meta, matches = _read_pdf(path, sha)
    return (meta, True) if matches else ({}, False)


def _pdf_paths(jobs, result=None):
    """PDF-Pfade, die die Ansicht fuer diese Auftraege beruehrt (Teil des Schluessels)."""
    paths_ = {job.get('pdf') for job in jobs if isinstance(job.get('pdf'), str)}
    if isinstance(result, dict):
        # PDF-Pfade aus document.json traegt nur das Ergebnis (entry['pdf']).
        paths_.update(entry.get('pdf') for book in result.get('books', ())
                      for entry in book.get('entries', ()) if isinstance(entry.get('pdf'), str))
        paths_.update(entry.get('pdf') for entry in result.get('unassigned', ())
                      if isinstance(entry.get('pdf'), str))
    return paths_


def _disk_file(runs, cache_dir):
    """Pfad des projektlokalen Platten-Caches oder None.

    Ordner: ``cache_dir``, sonst ``paths.cache_dir()`` (SCIENCEPDF_CACHE oder
    <Checkout>/.cache). Geschrieben wird nur, wenn der Ordner ausdruecklich
    gegeben ist, die Variable gesetzt ist oder die Laeufe im Checkout liegen -
    Testlaeufe mit Temp-Verzeichnissen und fremde Arbeitsordner bleiben aussen vor.
    """
    explicit = cache_dir is not None
    if cache_dir is None:
        cache_dir = paths.cache_dir()
    if cache_dir is None:
        return None
    try:
        runs_path = Path(runs).resolve()
    except OSError:
        return None
    root = paths.checkout_root()
    inside = root is not None and runs_path.is_relative_to(root.resolve())
    if not (explicit or inside or os.environ.get(paths.CACHE_ENV)):
        return None
    digest = hashlib.sha256(str(runs_path).casefold().encode('utf8')).hexdigest()[:16]
    return Path(cache_dir) / ('library-' + digest + '.json')


class Library:
    def __init__(self, app, runs, resolve, engine, cache_dir=None):
        self.path = app / 'book-labels.json'
        self.runs, self.resolve, self.engine = runs, resolve, engine
        self.lock = threading.Lock()
        # Die Ansicht kostet je Aufruf alle Seiten der Laeufe (Bildhash, Journal-
        # replay, Gruppenansicht). Sie aendert sich nur mit Auftraegen, Labels,
        # Laufartefakten, Journalereignissen oder PDF-Metadaten; der Schluessel
        # stempelt genau diese Quellen, der Treffer liefert nur eine Kopie.
        self._cache = None
        self._cache_lock = threading.Lock()
        # Zustand je Arbeitskopie (Dokument, Seiten, Freigabefortschritt), damit
        # eine Aenderung an einer Seite nicht alle anderen Laeufe neu bewertet.
        self._runs = {}
        # Seitenbezogene Ergebnisse (Seitenzahl, Gruppen, Freigaben) je Seitenstempel,
        # damit eine Aenderung an einer Seite nur diese Seite neu liest.
        self._pages = {}
        # PDF-Metadaten je Dateistempel: ein Treffer spart Hash und pypdf-Parse.
        self._pdfs = {}
        self._disk_file = _disk_file(runs, cache_dir)
        self._disk_checked = False
        self._dirty = False

    def _ensure_disk(self):
        """Platten-Cache einmalig laden; kaputte oder fremde Dateien ignorieren."""
        if self._disk_file is None or self._disk_checked:
            return
        with self._cache_lock:
            if self._disk_checked:
                return
            self._disk_checked = True
        try:
            raw = json.loads(self._disk_file.read_text(encoding='utf8'))
        except (OSError, ValueError):
            return
        if not isinstance(raw, dict) or raw.get('schema') != CACHE_SCHEMA:
            return
        pages, runs, pdfs = raw.get('pages'), raw.get('runs'), raw.get('pdfs')
        with self._cache_lock:
            if isinstance(pages, dict):
                for run, entries in pages.items():
                    if not isinstance(entries, dict):
                        continue
                    for page, item in entries.items():
                        if isinstance(item, list) and len(item) == 3 and isinstance(item[0], str):
                            self._pages[(run, page)] = (item[0], _tuplify(item[1]), tuple(_tuplify(item[2])))
            if isinstance(runs, dict):
                for run, entries in runs.items():
                    if not isinstance(entries, dict):
                        continue
                    for sha_key, item in entries.items():
                        if not (isinstance(item, list) and len(item) == 2 and isinstance(item[1], dict)):
                            continue
                        value = _tuplify(item[0])
                        if isinstance(value, tuple) and len(value) == 2 and isinstance(value[1], dict):
                            self._runs[(run, sha_key or None)] = (value, item[1])
            if isinstance(pdfs, dict):
                for path, item in pdfs.items():
                    if isinstance(item, list) and len(item) == 3 and isinstance(item[2], dict):
                        self._pdfs[path] = (_tuplify(item[0]), item[1], item[2])

    def _save_disk(self):
        """Dirty-Zustand atomar in den projektlokalen Cache schreiben."""
        if self._disk_file is None:
            return
        with self._cache_lock:
            if not self._dirty:
                return
            pages, runs, pdfs = {}, {}, {}
            for (run, page), (sha, page_stamp, outcome) in self._pages.items():
                pages.setdefault(run, {})[page] = [sha, _plain(page_stamp), _plain(outcome)]
            for (run, job_sha), (value, state) in self._runs.items():
                runs.setdefault(run, {})[job_sha or ''] = [_plain(value), _plain(state)]
            for path, (file_stamp, digest, meta) in self._pdfs.items():
                pdfs[path] = [_plain(file_stamp), digest, meta]
            payload = dict(schema=CACHE_SCHEMA, pages=pages, runs=runs, pdfs=pdfs)
            self._dirty = False
        temp = self._disk_file.with_name('.' + self._disk_file.name + '.' + uuid.uuid4().hex)
        try:
            self._disk_file.parent.mkdir(parents=True, exist_ok=True)
            temp.write_text(json.dumps(payload, ensure_ascii=False, separators=(',', ':')), encoding='utf8')
            os.replace(temp, self._disk_file)
        except OSError:
            with self._cache_lock:
                self._dirty = True
            try:
                temp.unlink(missing_ok=True)
            except OSError:
                pass

    def _prune(self, stamps):
        """Cache-Eintraege geloeschter Laeufe entfernen (Speicher und Datei klein halten)."""
        if stamps is None:
            return
        with self._cache_lock:
            for key in [key for key in self._pages if key[0] not in stamps]:
                del self._pages[key]
            for key in [key for key in self._runs if key[0] not in stamps]:
                del self._runs[key]

    def _signature(self, jobs, previous=None):
        try:
            jobs_key = json.dumps(jobs, sort_keys=True, ensure_ascii=False, default=str)
        except (TypeError, ValueError):
            return None, None  # nicht cachebar: immer frisch rechnen
        try:
            with os.scandir(self.runs) as scan:
                entries = sorted(scan, key=lambda item: item.name)
        except OSError:
            entries = []
        todo, pending = [], []
        for entry in entries:
            try:
                is_dir = entry.is_dir(follow_symlinks=False)
            except OSError:
                is_dir = False
            if is_dir:
                pending.append((entry.name, entry.path, _run_layout(entry.path, todo)))
            else:
                pending.append((entry.name, None, _entry_stamp(entry)))
        stats = _stat_many(todo)
        runs, stamps = [], {}
        for name, path, value in pending:
            if path is None:
                runs.append((name, value))
            elif value is None:
                runs.append((name, None))
            else:
                current = _assemble_run(value, stats)
                stamps[path] = current
                runs.append((name, current[0]))
        pdfs = tuple((path, stamp(path)) for path in sorted(_pdf_paths(jobs, previous)))
        return (jobs_key, stamp(self.path), tuple(runs), pdfs), stamps

    def overrides(self):
        if not self.path.exists() and not self.path.is_symlink():
            return {}
        data = read_json(self.path)
        if data.get('schema') != 1 or not isinstance(data.get('books'), dict):
            raise ValueError('Ungültige Bibliotheksmetadaten')
        return data['books']

    def entry(self, job, stamps=None):
        rid, ident = job.get('run_id'), job['id']
        job_sha = job.get('pdf_sha256')
        state = (self._load_run(rid, job_sha, stamps) if rid is not None else
                 dict(doc={}, pages=[], approved=0, total=0, unavailable=0, warning=None, ready=False))
        doc, warning, ready = state['doc'], state['warning'], state['ready']
        sha = doc.get('document_id', job_sha)
        if warning and rid is not None:
            sha = None  # Retain the row, but do not assign contradictory history to a book.
        return sha, doc, dict(id=ident, run_id=rid if ready else None, pdf=job.get('pdf') or doc.get('pdf'),
            status=job.get('status', 'unknown'), requested=job.get('pages'), pages=sorted(set(state['pages'])),
            ranges=ranges(state['pages']), created_ns=job.get('started_ns'), adopted=bool(job.get('adopted_from')),
            standalone=bool(job.get('standalone')), warning=warning, error=job.get('error'),
            page_states=job.get('page_states'), fallback=job.get('fallback'),
            review={'approved': state['approved'], 'total': state['total'], 'unavailable': state['unavailable']} if ready else None)

    def _load_run(self, rid, job_sha, stamps):
        """Dokument, Seiten und Freigabefortschritt einer Arbeitskopie.

        Der Zustand gilt fuer genau einen Laufstempel (plus Auftragsbindung) und
        wird je Lauf wiederverwendet; nur ein geaenderter Lauf rechnet seine
        Seitenansichten neu.
        """
        try:
            if not valid(IDENT, rid):
                raise ValueError('Ungültige Arbeitskopie')
            run = self.resolve(rid)
            current = stamps.get(str(run)) if stamps is not None else None
            if current is None:
                current = run_stamp(run)
            page_stamps = current[1] if current is not None else {}
            current = current[0] if current is not None else None
            cache_key = (str(run), job_sha)
            with self._cache_lock:
                hit = self._runs.get(cache_key)
            if hit is not None and current is not None and hit[0] == current:
                return hit[1]
            state = dict(doc={}, pages=[], approved=0, total=0, unavailable=0, warning=None, ready=False)
            try:
                doc = read_json(run / 'document.json')
                sha = doc.get('document_id')
                if not valid(SHA, sha) or (job_sha is not None and job_sha != sha):
                    raise ValueError('PDF-Bindung von Auftrag und Arbeitskopie widersprüchlich')
                state['doc'] = doc
                engine = self.engine(run)
                state['ready'] = True
                for key in engine.pages():
                    outcome = self._page_state(run, key, sha, page_stamps.get(key), engine)
                    if outcome[0] != 'missing':
                        state['pages'].append(outcome[1])
                    if outcome[0] == 'ok':
                        state['total'] += outcome[2]
                        state['approved'] += outcome[3]
                    else:
                        state['unavailable'] += 1
            except (OSError, ValueError, TypeError, KeyError, web._Problem) as exc:
                state['doc'] = {}
                state['warning'] = str(exc)
            if current is not None:
                with self._cache_lock:
                    self._runs[cache_key] = (current, state)
                    self._dirty = True
            return state
        except (OSError, ValueError, TypeError, KeyError, web._Problem) as exc:
            return dict(doc={}, pages=[], approved=0, total=0, unavailable=0, warning=str(exc), ready=False)

    def _page_state(self, run, key, sha, page_stamp, engine):
        """Pruefergebnis einer Seite: ('ok', seite, gruppen, freigaben),
        ('broken', seite) oder ('missing',).

        Wie zuvor zaehlt eine Seite, deren Quellbindung stimmt, aber deren
        Ansicht nicht reviewbar ist, als gelistete Seite und als 'unavailable'.
        """
        cache_key = (str(run), key)
        if page_stamp is not None:
            with self._cache_lock:
                hit = self._pages.get(cache_key)
            if hit is not None and hit[0] == sha and hit[1] == page_stamp:
                return hit[2]
        try:
            src = read_json(run / key / 'source/page.json')
            n = src['page']['physical']
            if (type(n) is not int or n < 1 or n != int(key[1:])
                    or src['document']['sha256'] != sha):
                raise ValueError('PDF-Seitenbindung widersprüchlich')
        except (OSError, ValueError, TypeError, KeyError, web._Problem):
            outcome = ('missing',)
        else:
            try:
                view = engine.view(key)
                if not view['reviewable']:
                    raise ValueError('Reviewbindung nicht verfügbar')
                outcome = ('ok', n, len(view['groups']),
                           sum(g['state'] == 'approved' and not g['conflict'] for g in view['groups']))
            except (OSError, ValueError, TypeError, KeyError, web._Problem):
                outcome = ('broken', n)
        if page_stamp is not None:
            with self._cache_lock:
                self._pages[cache_key] = (sha, page_stamp, outcome)
                self._dirty = True
        return outcome

    def _pdf_labels(self, path, sha):
        """PDF-Metadaten mit Dateistempel-Cache; ein Treffer liest die Datei nicht."""
        current = stamp(path)
        if current is not None:
            with self._cache_lock:
                hit = self._pdfs.get(path)
            if hit is not None and hit[0] == current:
                return (hit[2], True) if hit[1] == sha else ({}, False)
        digest, meta, matches = _read_pdf(path, sha)
        if current is not None and matches:
            # Nur bestaetigte Bindungen cachen: ein Digest-Fehlschlag traegt keine
            # Metadaten, die spaeter zu einem anderen sha passen koennten.
            with self._cache_lock:
                self._pdfs[path] = (current, digest, meta)
                self._dirty = True
        return (meta, True) if matches else ({}, False)

    def collect(self, jobs):
        jobs = list(jobs)
        self._ensure_disk()
        with self._cache_lock:
            cached = self._cache
        previous = cached[1] if cached is not None else None
        key, stamps = self._signature(jobs, previous)
        if key is not None and cached is not None and cached[0] == key:
            return copy.deepcopy(cached[1])
        self._prune(stamps)
        result = self._collect(jobs, stamps)
        if key is not None:
            # Zweite Signatur nur, wenn das Ergebnis andere PDF-Pfade kennt als
            # der Schluessel (Pfade aus document.json); sonst ist er schon gueltig.
            settled = key if _pdf_paths(jobs, result) == _pdf_paths(jobs, previous) else self._signature(jobs, result)[0]
            if settled is not None:
                with self._cache_lock:
                    self._cache = (settled, result)
        self._save_disk()
        return copy.deepcopy(result)

    def _collect(self, jobs, stamps=None):
        jobs = list(jobs)
        known = {j.get('run_id') for j in jobs}
        for path in sorted(self.runs.iterdir()) if self.runs.exists() else ():
            if valid(IDENT, path.name) and path.name not in known and web._plain(path, folder=True):
                jobs.append(dict(id=path.name, run_id=path.name, status='ready', standalone=True))
        books, unassigned, labels = {}, [], self.overrides()
        for job in jobs:
            sha, doc, entry = self.entry(job, stamps)
            # Eine Arbeitskopie ohne jede Seite ist der Rest eines abgebrochenen Imports:
            # sie ist nicht pruefbar und wuerde die Bibliothek nur mit einem Geistereintrag fuellen.
            if job.get('standalone') and not entry['pages']:
                continue
            if not valid(SHA, sha):
                unassigned.append(entry)
                continue
            book = books.setdefault(sha, dict(sha256=sha, entries=[], paths=[], docs=[], page_entries={}))
            book['entries'].append(entry)
            for path in (doc.get('pdf'), entry['pdf']):
                if isinstance(path, str) and path not in book['paths']:
                    book['paths'].append(path)
            book['docs'].append(doc)
            for page in entry['pages']:
                book['page_entries'].setdefault(str(page), []).append(entry['id'])
        for sha, book in books.items():
            for status in ('failed', 'processing', 'waiting'):
                book[status+'_pages'] = sorted({int(n) for e in book['entries'] for n,s in
                    (e['page_states'] or {}).items() if n.isdecimal() and s.get('status')==status})
            meta = {}
            for path in book['paths']:
                meta, matches = self._pdf_labels(path, sha)
                if matches:
                    break
            manual = labels.get(sha, {})
            project = PROJECT_BOOKS.get(sha, ('', ''))
            book['manual'] = manual
            docs, paths = book.pop('docs'), book.pop('paths')
            for idx, (field, default) in enumerate((('title', Path(paths[0]).name if paths else 'Titel unbekannt'),
                                                    ('author', 'Autor unbekannt'))):
                recorded = next((label(d.get(field)) or label((d.get('metadata') or {}).get(field))
                                 for d in docs if label(d.get(field)) or
                                 (isinstance(d.get('metadata'), dict) and label(d['metadata'].get(field)))), '')
                options = ((label(manual.get(field)), 'manual'), (meta.get(field), 'pdf'),
                           (recorded or project[idx], 'project'), (default, 'fallback'))
                book[field], book[field+'_source'] = next((value, origin) for value, origin in options if value)
            book['ranges'] = ranges(int(n) for n in book['page_entries'])
            book['page_count'] = len(book['page_entries'])
        return dict(books=sorted(books.values(), key=lambda b: (b['title'].casefold(), b['sha256'])), unassigned=unassigned)

    def update(self, jobs, sha, title, author):
        if not valid(SHA, sha) or any(type(s) is not str or len(s) > 240 or any(ord(c) < 32 for c in s)
                                     for s in (title, author)):
            raise ValueError('Ungültige Buchmetadaten')
        with self.lock:
            if not any(b['sha256'] == sha for b in self.collect(jobs)['books']):
                raise ValueError('Buch nicht gefunden')
            data = self.overrides()
            values = {k: label(v) for k, v in dict(title=title, author=author).items() if label(v)}
            if values:
                data[sha] = values
            else:
                data.pop(sha, None)
            with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=self.path.parent,
                                             prefix='.book-labels-', delete=False) as file:
                temp = Path(file.name)
                try:
                    json.dump(dict(schema=1, books=data), file, ensure_ascii=True, indent=2)
                    file.close()
                    temp.replace(self.path)
                finally:
                    temp.unlink(missing_ok=True)
        return dict(sha256=sha, manual=values)
