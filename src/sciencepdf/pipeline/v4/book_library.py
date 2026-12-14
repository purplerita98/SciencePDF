"""Read-only projection of jobs and review copies, plus a separate label overlay."""
import hashlib
import json
import re
import tempfile
import threading
from pathlib import Path

from . import web

SHA = re.compile('[0-9a-f]{64}')
IDENT = re.compile('[0-9a-f]{32}')
# Explicit project bibliography, tied to the imported byte versions, never filenames.
PROJECT_BOOKS = {
    '1478d1f63a15a69d84a25f1d91ddfa3c37299904eeeda543186f0a09372ab5a6':
        ('Logic and Structure', 'Dirk van Dalen'),  # quality-q1/EXTRACTION-QUALITY-Q1.md
    '94d1f5a7af0571d783e89a39b8996de4395d775a81383635b54c761fd37e9373':
        ('Basic Mathematics', 'Serge Lang'),  # quality-q2f/Q2F-FINAL.md
}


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


def pdf_labels(path, sha):
    try:
        from pypdf import PdfReader
        with Path(path).open('rb') as stream:
            if hashlib.file_digest(stream, 'sha256').hexdigest() != sha:
                return {}, False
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
                return result, True
            except Exception:
                return {}, True  # Metadata is advisory, not an identity binding.
    except (ImportError, OSError, ValueError):
        return {}, False


class Library:
    def __init__(self, app, runs, resolve, engine):
        self.path = app / 'book-labels.json'
        self.runs, self.resolve, self.engine = runs, resolve, engine
        self.lock = threading.Lock()

    def overrides(self):
        if not self.path.exists() and not self.path.is_symlink():
            return {}
        data = read_json(self.path)
        if data.get('schema') != 1 or not isinstance(data.get('books'), dict):
            raise ValueError('Ungültige Bibliotheksmetadaten')
        return data['books']

    def entry(self, job):
        rid, ident = job.get('run_id'), job['id']
        job_sha = job.get('pdf_sha256')
        doc, pages, approved, total, unavailable = {}, [], 0, 0, 0
        warning = None
        ready = False
        if rid is not None:
            try:
                if not valid(IDENT, rid):
                    raise ValueError('Ungültige Arbeitskopie')
                run = self.resolve(rid)
                doc = read_json(run / 'document.json')
                sha = doc.get('document_id')
                if not valid(SHA, sha) or (job_sha is not None and job_sha != sha):
                    raise ValueError('PDF-Bindung von Auftrag und Arbeitskopie widersprüchlich')
                engine = self.engine(run)
                ready = True
                for key in engine.pages():
                    try:
                        src = read_json(run / key / 'source/page.json')
                        n = src['page']['physical']
                        if (type(n) is not int or n < 1 or n != int(key[1:])
                                or src['document']['sha256'] != sha):
                            raise ValueError('PDF-Seitenbindung widersprüchlich')
                        pages.append(n)
                        view = engine.view(key)
                        if not view['reviewable']:
                            raise ValueError('Reviewbindung nicht verfügbar')
                        total += len(view['groups'])
                        approved += sum(g['state'] == 'approved' and not g['conflict'] for g in view['groups'])
                    except (OSError, ValueError, TypeError, KeyError, web._Problem):
                        unavailable += 1
            except (OSError, ValueError, TypeError, KeyError, web._Problem) as exc:
                doc = {}
                warning = str(exc)
        sha = doc.get('document_id', job_sha)
        if warning and rid is not None:
            sha = None  # Retain the row, but do not assign contradictory history to a book.
        return sha, doc, dict(id=ident, run_id=rid if ready else None, pdf=job.get('pdf') or doc.get('pdf'),
            status=job.get('status', 'unknown'), requested=job.get('pages'), pages=sorted(set(pages)),
            ranges=ranges(pages), created_ns=job.get('started_ns'), adopted=bool(job.get('adopted_from')),
            standalone=bool(job.get('standalone')), warning=warning, error=job.get('error'),
            page_states=job.get('page_states'), fallback=job.get('fallback'),
            review={'approved': approved, 'total': total, 'unavailable': unavailable} if ready else None)

    def collect(self, jobs):
        jobs = list(jobs)
        known = {j.get('run_id') for j in jobs}
        for path in sorted(self.runs.iterdir()) if self.runs.exists() else ():
            if valid(IDENT, path.name) and path.name not in known and web._plain(path, folder=True):
                jobs.append(dict(id=path.name, run_id=path.name, status='ready', standalone=True))
        books, unassigned, labels = {}, [], self.overrides()
        for job in jobs:
            sha, doc, entry = self.entry(job)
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
                meta, matches = pdf_labels(path, sha)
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
