"""Publish verified artifact bindings per page, without rewriting review history."""
import argparse
import os
import re
import shutil
import time
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

from sciencepdf.extraction.core.store import digest, key
from sciencepdf.review.core.review import atomic_json
from . import pipeline as pl, web

OK = {'review_required', 'no_automatic_conflict'}
PAUSE = ('timeout_', 'transport_error', 'server_busy')


@contextmanager
def exclusive(path):
    # OS releases the byte lock even when an app/worker is killed.
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('a+b') as stream:
        if os.name == 'nt':
            import msvcrt
            stream.seek(0)
            msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def options(data):
    if data is None:
        return None
    if type(data) is not dict or set(data) != {'temperature', 'max_tokens'}:
        raise ValueError('Temperatur und Ausgabetokenlimit zusammen angeben')
    t, n = data['temperature'], data['max_tokens']
    if type(t) not in (int, float) or not 0 <= t <= 1 or type(n) is not int or not 128 <= n <= 8192:
        raise ValueError('Temperatur 0–1, Ausgabetoken 128–8192')
    return dict(temperature=t, max_tokens=n)


def checked_page(origin, sha, n, root=None):
    """Require a completed source/draft/control triple and its original bindings."""
    pn = f'p{n:06}'
    page = origin / pn
    doc = pl.read(origin / 'document.json')
    if (doc['document_id'] != sha or doc['version'] != origin.name
            or key(doc['config']) != doc['version']):
        raise ValueError('Digest der OCR-Revision stimmt nicht')
    if root is not None and not origin.resolve().is_relative_to(root.resolve()):
        raise ValueError('Versuch außerhalb des erlaubten Arbeitsverzeichnisses')
    if not web._plain(page, folder=True):
        raise ValueError('Seitenausgabe fehlt')
    status = pl.read(page / 'status.json')
    if status.get('status') not in OK or status.get('physical') != n or status.get('visual_verified') is not False:
        raise ValueError(status.get('error') or 'Seite nicht abgeschlossen')
    manifests = {}
    for name in ('source', 'draft', 'control'):
        stage = page / name
        if not web._plain(stage, folder=True) or any(not web._plain(p, folder=p.is_dir()) for p in stage.rglob('*')):
            raise ValueError('Unsicherer OCR-Artefaktpfad')
        manifest = stage / '_manifest.json'
        if pl.read(manifest) != pl.checks(stage):
            raise ValueError(f'Manifestkonflikt: Seite {n} / {name}')
        manifests[name] = digest(manifest)
    src = pl.read(page / 'source/page.json')
    bundle = pl.read(page / 'source/manifest.json')
    img = digest(page / 'source/page.png')
    record = pl.read(page / 'draft/record.json')
    control = pl.read(page / 'control/result.json')
    reply = record['reply']['choices'][0]
    text = (page / 'draft/page.md').read_bytes()
    if (src['document']['sha256'] != sha or src['page']['physical'] != n
            or src['page']['render']['sha256'] != img or bundle['page.png'] != img
            or bundle['page.json'] != digest(page / 'source/page.json')
            or record.get('success') is not True or record.get('finish') != 'stop'
            or record.get('error') or reply['finish_reason'] != 'stop' or reply['message'].get('reasoning_content')
            or reply['message']['content'] != record['text'] or record['text'].encode('utf8') != text or not text.strip()
            or record['config'] != doc['config'] or record['image_sha256'] != img
            or record['source'] != dict(document_id=sha, physical=n, version=origin.name, image_sha256=img, scope='page')
            or control.get('page_ref') != dict(physical=n, render_sha256=img, document_sha256=sha, bundle_id=src['bundle_id'])
            or control.get('draft_sha256') != digest(page / 'draft/page.md') or control.get('render_bound') is not True
            or control.get('visual_verified') is not False):
        raise ValueError(f'Quell-, Draft- oder Kontrollbindung widersprüchlich: Seite {n}')
    return page, dict(schema='q2j-page-1', document_id=sha, physical=n, image_sha256=img,
                      origin=str(origin), revision=origin.name, origin_document_sha256=digest(origin/'document.json'),
                      manifests=manifests, status_sha256=digest(page/'status.json'),
                      settings=record['config']['settings'], draft_sha256=control['draft_sha256'])


def publish(origin, run, sha, n, work):
    source, bind = checked_page(origin, sha, n, work)
    dest = run / source.name
    if dest.exists():
        if pl.read(dest / 'import-provenance.json') != bind:
            raise ValueError('Existierende Arbeitsseite wird nicht ersetzt')
        return
    temporary = run / ('.page-' + uuid4().hex)
    temporary.mkdir()
    try:
        for name in ('source', 'draft', 'control'):
            shutil.copytree(source/name, temporary/name)
            if pl.checks(temporary/name) != pl.read(temporary/name/'_manifest.json') or digest(temporary/name/'_manifest.json') != bind['manifests'][name]:
                raise ValueError('OCR-Artefakt änderte sich beim Kopieren')
        shutil.copyfile(source/'status.json', temporary/'status.json')
        if digest(temporary/'status.json') != bind['status_sha256']:
            raise ValueError('OCR-Status änderte sich beim Kopieren')
        atomic_json(temporary/'import-provenance.json', bind)
        os.rename(temporary, dest)
    finally:
        if temporary.exists():
            shutil.rmtree(temporary)


def attempt(pdf, n, paths, params, extraction):
    failed, origin = pl.do_import(pdf, str(n), workspace=paths, extraction_workspace=extraction, **params)
    if failed:
        result = pl.read(origin / f'p{n:06}' / 'status.json')
        return origin, result['error']
    return origin, None


def execute(jobfile, work, runs, root):
    import psutil
    job = pl.read(jobfile)
    jid, sha = job['id'], job['pdf_sha256']
    job.update(child_pid=os.getpid(), child_started=psutil.Process().create_time())
    atomic_json(jobfile, job)
    pdf = Path(job['pdf'])
    if not re.fullmatch(r'[0-9a-f]{32}', jid) or digest(pdf) != sha:
        raise ValueError('Auftrags-ID oder Original-PDF widersprüchlich')
    run = runs / jid
    inventory = job['page_states']
    job.pop('error', None)
    def save():
        atomic_json(jobfile, job)
    def state(n, status, **extra):
        inventory[str(n)] = dict(status=status, **extra)
        save()
    # The per-job copy has a stable identity; each page carries its independent OCR revision.
    if not run.exists():
        stage = runs / ('.run-' + uuid4().hex)
        stage.mkdir(parents=True, exist_ok=False)
        try:
            atomic_json(stage/'document.json', dict(schema='4.0', document_id=sha, pdf=str(pdf),
                page_count=job['page_count'], version='q2j:'+jid, config={'schema':'q2j-mixed-1'}, chapters=None))
            os.rename(stage,run)
        finally:
            if stage.exists():
                shutil.rmtree(stage)
    if (not web._plain(run, folder=True) or pl.read(run/'document.json').get('version') != 'q2j:'+jid
            or pl.read(run/'document.json')['document_id'] != sha):
        raise ValueError('Arbeitskopie gehört nicht zu diesem Q2J-Auftrag')
    job.update(run_id=jid, status='running')
    save()
    target = work / jid
    old_runs = sorted({p.parent for p in target.glob(f'{sha}/*/document.json')} |
                      {p.parent for p in (target/'a').glob(f'*/*/{sha}/*/document.json')})
    fallback = options(job['fallback'])
    # Always recover ALL completed legacy pages before invoking the model.
    for k in inventory:
        n = int(k)
        existing = run / f'p{n:06}'
        if existing.is_dir():
            bind = pl.read(existing/'import-provenance.json')
            if (bind.get('schema') != 'q2j-page-1' or bind.get('physical') != n or bind.get('document_id') != sha
                or digest(existing/'status.json') != bind['status_sha256']
                or any(digest(existing/name/'_manifest.json') != value or pl.read(existing/name/'_manifest.json') != pl.checks(existing/name)
                       for name,value in bind['manifests'].items())):
                raise ValueError('Ungeklärte bereits veröffentlichte Seite')
            state(n, 'imported', revision=bind['revision'], recovered=inventory[k].get('recovered', True))
            continue
        diagnostic = None
        for origin in old_runs:
            if not (origin / f'p{n:06}' / 'status.json').is_file():
                continue
            try:
                publish(origin, run, sha, n, work)
            except (OSError, ValueError, KeyError, TypeError, IndexError) as exc:
                diagnostic = str(exc)
            else:
                state(n, 'imported', revision=origin.name, recovered=True)
                break
        if diagnostic and inventory[k]['status'] != 'imported':
            state(n, 'failed', error=diagnostic)
    if not job.get('recover_only') and any(inventory[str(n)]['status'] != 'imported' for n in job['retry_pages']):
        # One cooperating worker for the local Pepper service, including separate workspaces.
        with exclusive(root/'v4-work'/'q2j-pepper.lock'):
            for n in job['retry_pages']:
                if inventory[str(n)]['status'] == 'imported':
                    continue
                if digest(pdf) != sha:
                    raise ValueError('Original-PDF wurde verändert')
                state(n, 'processing')
                # Separate attempt namespaces so a manual retry is never a hidden cache hit.
                path = target / 'a' / uuid4().hex[:16]
                origin = None
                try:
                    manual = options(job.get('manual'))
                    origin, error = attempt(pdf, n, path/'p', manual or dict(temperature=0, max_tokens=4096), target/'extraction')
                    if manual is None and fallback and error and error.startswith('length:'):
                        origin, error = attempt(pdf, n, path/'f', fallback, target/'extraction')
                    if not error:
                        publish(origin, run, sha, n, work)
                        state(n, 'imported', revision=origin.name)
                        continue
                except (OSError, ValueError, KeyError, TypeError) as exc:
                    error = str(exc)
                state(n, 'failed', error=error, attempt_path=str(path))
                if error.startswith(PAUSE) or '8085' in error:
                    job['error'] = 'OCR angehalten; kein automatischer Retry nach Transport-/Serverfehler.'
                    save()
                    break


def main():
    p = argparse.ArgumentParser()
    p.add_argument('jobfile', type=Path)
    p.add_argument('work', type=Path)
    p.add_argument('runs', type=Path)
    p.add_argument('root', type=Path)
    a = p.parse_args()
    pl.ROOT, pl.WORK = a.root, a.root/'v4-work'
    with exclusive(a.jobfile.with_name('q2j-job.lock')):
        try:
            execute(a.jobfile, a.work, a.runs, a.root)
        except Exception as exc:
            job = pl.read(a.jobfile)
            job['error'] = str(exc)
            print('Q2J:', exc, flush=True)
            atomic_json(a.jobfile, job)
        finally:
            job = pl.read(a.jobfile)
            for s in job['page_states'].values():
                if s['status'] == 'processing':
                    s.update(status='failed', error='Verarbeitung vor Veröffentlichung unterbrochen')
            done = sum(s['status'] == 'imported' for s in job['page_states'].values())
            job.update(status='ready' if done == len(job['page_states']) else 'partial' if done else 'failed',
                       finished_ns=time.time_ns())
            atomic_json(a.jobfile, job)


if __name__ == '__main__':
    main()
