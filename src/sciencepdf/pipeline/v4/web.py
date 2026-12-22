"""Dependency-free review of one v4 run. Only review/ receives writes in the run."""

import base64
import errno
import hashlib
import hmac
import json
import os
import re
import secrets
import shutil
import stat
import tempfile
import traceback
from collections import Counter
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

_PAGE = r'p[0-9]{6,12}'
_ROUTE = re.compile(rf'/api/pages/({_PAGE})(?:/(review|engine|time|image/[0-9a-f]{{64}}))?')
_PNG = b'\x89PNG\r\n\x1a\n'
_MAX_REQUEST = 1024 * 1024


class _Problem(Exception):
    """HTTP-Problem mit Status; der Text ist nur unter 500 fuer den Client bestimmt."""
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


class _Integrity(_Problem):
    """Journal-, Replay- oder Hierarchiefehler.

    Kein Clientfehler: die Anfrage war nicht falsch, der Bestand ist es. Solche
    Fehler muessen als 500 sichtbar werden, nicht als 400 (die fruehere
    `except ValueError -> 400`-Kette hat Hierarchie- und Replayfehler verschluckt).
    """

    def __init__(self, message):
        super().__init__(500, message)


class _BadRequest(_Problem):
    """Eingabefehler des Clients (400) - ausdruecklich, nicht ueber ValueError.

    `ValueError` bleibt den Bestands-/Programmfehlern vorbehalten und wird als
    500 ohne internen Text beantwortet. Wer eine Anfrage ablehnt, weil sie falsch
    ist, sagt das hier (und darf den Text an den Client geben).
    """

    def __init__(self, message):
        super().__init__(400, message)


# Feste Meldung fuer 5xx: interne Details (Pfade, Replay, Bestand) bleiben im Log.
_SERVER_ERROR = ('Interner Fehler: der Bestand konnte nicht gelesen oder die Freigabe nicht '
                 'gespeichert werden. Details stehen im Server-Log.')


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _json(value):
    return json.dumps(value, ensure_ascii=True, allow_nan=False, sort_keys=True).encode('ascii')


def _decode(raw):
    def invalid(value):
        raise ValueError(value)

    def pairs(items):
        result = dict(items)
        if len(result) != len(items):
            raise ValueError('Duplicate JSON member')
        return result
    value = json.loads(raw.decode('utf-8'), parse_constant=invalid, object_pairs_hook=pairs)
    if not isinstance(value, dict):
        raise ValueError('Expected a JSON object')
    return value


def _plain(path, folder=False):
    """Reject symlinks and Windows reparse points, including directory junctions."""
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    return (not getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
            and (stat.S_ISDIR(info.st_mode) if folder else stat.S_ISREG(info.st_mode)))


def _read(root, *parts, limit=16 * 1024 * 1024):
    path = root
    for part in parts[:-1]:
        path /= part
        if not _plain(path, folder=True):
            return None
    path /= parts[-1]
    if _plain(path):
        with path.open('rb') as stream:
            # Nur die tatsaechliche Groesse anfordern: `read(limit + 1)` fordert
            # bei BufferedReader einen Puffer von bis zu 64 MB pro Aufruf an,
            # auch wenn die Datei wenige Kilobyte hat. Bei der Bibliotheksansicht
            # (jede Seite, jedes Bild) kostete das mehrere Sekunden.
            size = os.fstat(stream.fileno()).st_size
            if size > limit:
                return None
            raw = stream.read(size + 1)
            if len(raw) == size + 1:
                # Datei waehrend des Lesens gewachsen: in kleinen Bloecken bis
                # limit + 1 weiterlesen, nie einen grossen Puffer anfordern.
                chunks = [raw]
                total = len(raw)
                while total <= limit:
                    chunk = stream.read(min(1 << 20, limit + 1 - total))
                    if not chunk:
                        break
                    chunks.append(chunk)
                    total += len(chunk)
                raw = b''.join(chunks)
        if len(raw) <= limit:
            return raw
    return None


def _object(raw, where=None):
    """JSON-Objekt oder leere Abbildung.

    `where` macht den Aufruf strikt: eine unlesbare Datei ist dann ein
    Integritaetsfehler (500), keine leere Seite. Ohne `where` bleibt der
    historische, nachsichtige Pfad fuer optionale Beigaben (z.B. Excerpts).
    """
    if raw is None:
        if where is not None:
            raise _Integrity('%s fehlt' % where)
        return {}
    try:
        return _decode(raw)
    except (ValueError, UnicodeError, RecursionError) as exc:
        if where is not None:
            raise _Integrity('%s ist nicht lesbar: %s' % (where, exc)) from exc
        return {}


def _text(raw):
    try:
        return raw.decode('utf-8') if raw is not None else None
    except UnicodeError:
        return None


def _excerpt(run, page, stage):
    text = _text(_read(run, page, stage, 'page.md'))
    if text is None:
        text = _object(_read(run, page, stage, 'record.json')).get('text')
    return text if isinstance(text, str) else None


def _image(run, page):
    raw = _read(run, page, 'source', 'page.png', limit=64 * 1024 * 1024)
    return raw if raw and raw.startswith(_PNG) else None


def _events(run, page):
    root = run / 'review'
    path = root / page
    for directory in (root, path):
        if _plain(directory, folder=True):
            continue
        # Ein paralleler Schreiber legt das Verzeichnis zwischen zwei Pruefungen
        # an; das ist kein unsicherer Pfad. Nur ein real vorhandener, nicht
        # regulaerer Pfad (Symlink, Reparse-Point, Datei) bleibt ein Fehler.
        if not os.path.lexists(directory) or _plain(directory, folder=True):
            return []
        raise _Integrity('Unsafe review directory')
    events = []
    for entry in sorted(path.iterdir()):
        if not re.fullmatch(r'[0-9]{12}\.json', entry.name):
            continue
        raw = _read(run, 'review', page, entry.name, limit=2 * _MAX_REQUEST)
        if raw is None or entry.name != f'{len(events) + 1:012}.json':
            raise _Integrity('Unsafe or incomplete review history')
        events.append(_decode(raw))
    return events


def _append(run, page, revision, event):
    root = run / 'review'
    directory = root / page
    for path in (root, directory):
        path.mkdir(exist_ok=True)
        if not _plain(path, folder=True):
            raise _Integrity('Unsafe review directory')
    # Ein Gruppenereignis ohne Zustandsfelder ist der Bypass, den die Reviewrunde
    # bewiesen hat: Freigabe ohne actor/human_confirmed/region_origin. Das Gate
    # prueft deshalb hier, unmittelbar vor dem Publish (letzte Schranke).
    from .review_gate import check_event, check_state_fields

    if event.get('engine') == _GROUP_ENGINE:
        check_event(event)
    elif event.get('engine') in ('review-page-batch-1', 'review-page-corrections-1'):
        if type(event.get('cause')) is not dict or type(event.get('schema')) is not str:
            raise _Problem(500, 'Journalereignis ohne cause/schema')
        operation = 'map_approve' if event['engine'] == 'review-page-batch-1' else 'correct_units'
        # Das Sammelereignis selbst wird gegen die Uebergangstabelle geprueft, nicht
        # nur auf Anwesenheit der Felder: ein gefaelschtes previous_state/state_after
        # wurde vorher akzeptiert und erst beim naechsten Lesen zum 500.
        check_state_fields(event, operation)
        items = event.get('items')
        if type(items) is not list or not items:
            raise _Problem(500, 'Sammelereignis ohne Items')
        for item in items:
            if type(item) is not dict or 'state_after' not in item:
                raise _Problem(500, 'Journalitem ohne Zustandsfelder')
            check_event(item) if operation == 'map_approve' else check_state_fields(item, operation)
    # Publish complete immutable events without clobbering a concurrent reviewer.
    with tempfile.NamedTemporaryFile(dir=directory, delete=False) as stream:
        temp = Path(stream.name)
    try:
        with temp.open('wb') as stream:
            stream.write(_json(event))
            stream.flush()
            os.fsync(stream.fileno())
        target = directory / f'{revision + 1:012}.json'
        try:
            os.link(temp, target)
        except FileExistsError as exc:
            raise _Problem(409, 'Review changed. Reload before making a decision.') from exc
        except OSError as exc:
            # Windows meldet bei parallelen Schreibern Sperrverletzungen statt
            # FileExists. Nur diese Sperrfaelle sind ein Konflikt (nichts wurde
            # committed); ein anderer Schreibfehler (z.B. Platte voll) ist 500,
            # nicht 409 - sonst sieht der Client einen Konflikt, den er nie loesen kann.
            if isinstance(exc, PermissionError) or exc.errno in (errno.EEXIST, errno.EPERM,
                                                                 errno.EACCES, errno.EBUSY):
                raise _Problem(409, 'Review changed. Reload before making a decision.') from exc
            # Jeder andere Schreibfehler (Platte voll, defektes Ziel) ist ein
            # Serverfehler; ein 409 wuerde den Client in eine Neulade-Schleife schicken.
            raise _Problem(500, 'Review konnte nicht veröffentlicht werden: %s' % exc) from exc
    finally:
        # Die Freigabe ist mit dem Link bereits dauerhaft: eine gesperrte oder
        # fehlende Temp-Datei darf daraus keine Fehlerantwort machen.
        try:
            temp.unlink()
        except OSError:
            pass


_LEGACY_NODE = ('correct', 'approve', 'revoke')
# Zustandsfelder eines Gruppenereignisses: im Altbestand fehlen sie, neue
# Schreiber setzen sie zwingend (der Reader akzeptiert beide Formen).
_STATE_OPTIONAL = {'schema', 'previous_state', 'state_after', 'transitions', 'transition', 'cause',
                   'state_scope', 'offered_checked', 'attestation', 'region_attested', 'settled',
                   'accepted'}
_GROUP_ENGINE = 'review-groups-1'
_GROUP_OPERATIONS = ('approve', 'map_approve', 'confirm', 'correct', 'revoke', 'defer', 'reopen', 'map', 'unmap', 'hint')
# Erlaubte Entscheidungsnamen je Operation. Neue Ereignisse nennen die Tat
# (`proposal`/`deferred`/`unmapped`); Altjournale schrieben fuer Nicht-Freigaben
# `correct`/`revoke` mit human_confirmed=False und bleiben lesbar.
_DECISION_NAME = {'approve': 'approve', 'map_approve': 'approve', 'confirm': 'confirm',
                  'correct': 'correct', 'revoke': 'revoke', 'map': 'proposal', 'unmap': 'unmapped',
                  'defer': 'deferred', 'reopen': 'proposal'}
DECISION_ACTIONS = {op: ((name, 'revoke', 'correct') if op in ('map', 'unmap', 'defer', 'reopen')
                         else (name,))
                    for op, name in _DECISION_NAME.items()}
DECISION_ACTIONS['hint'] = ()


class _Projection:
    """Replay at the graph revision at which each journal record was written."""

    def __init__(self, page, control, draft_sha, image_sha, reviewable, history):
        self.page = page
        self.control = control
        self.control_sha = _sha(_json(control))
        self.draft_sha, self.image_sha = draft_sha, image_sha
        self.reviewable = reviewable
        self.history = history
        self.original = {k: n.get('text') for k, n in self.lookup.items()}
        self.generation = {}
        self.latest = {}
        self.group_events = {}
        self.used_ids = set(self.lookup)
        self.page_edits = False
        # Journal als Zustandsautoritaet: `states[gruppe]` ist der letzte
        # journalisierte `state_after`, `legacy_groups` sind Gruppen, deren
        # Ereignisse keine Zustandsfelder tragen (Altbestand). Die Kette wird
        # beim Replay geprueft; ein Bruch ist ein Integritaetsfehler (500).
        self.states = {}
        self.state_at = {}
        self.legacy_groups = set()

    def _advance(self, group, previous, after, where, expected=None, index=None):
        """Eine Zustandsstufe des Journals anwenden - oder als Bruch abbrechen."""
        current = self.states.get(group)
        if current is None:
            # Ohne journalisierte Stufe leitet der Reader den Vorzustand aus dem
            # Altbestand ab - dieselbe Funktion wie der Schreiber. Der behauptete
            # `previous_state` des Ereignisses ist NIE Quelle dieses Vorzustands.
            current = self.legacy_state(group, index)
            if current is None:
                raise _Integrity('Journalzustand nicht ableitbar (%s): Gruppe %r unbekannt oder mehrdeutig'
                                 % (where, group))
        if previous != current:
            raise _Integrity('Journalzustand inkonsistent (%s): previous_state %r, Replay %r'
                             % (where, previous, current))
        if expected is not None:
            if expected == []:
                # Kein Zustandswechsel (hint, reine Ordnungsschritte): `transitions`
                # ist leer, dann muss `state_after` den Zustand bestaetigen statt
                # eine Stufe zu erfinden. Sonst brach der Reader genau das Ereignis
                # ab, das der Writer fuer einen Hinweis geschrieben hatte.
                if after != previous:
                    raise _Integrity('Journalzustand inkonsistent (%s): state_after %r ohne '
                                     'Zustandswechsel (erwartet %r)' % (where, after, previous))
            elif after not in expected:
                raise _Integrity('Journalzustand inkonsistent (%s): state_after %r nicht in %r'
                                 % (where, after, expected))
        self.states[group] = after
        self.state_at[group] = where

    def legacy_state(self, group, before=None):
        """Zustand einer Gruppe ohne Journalstufe - aus dem Altbestand abgeleitet.

        Dieselbe Ableitung, die `review_engine.view` fuer Altjournale benutzt:
        alle Mitglieder einzeln freigegeben -> `approved`, einige -> `partial`,
        sonst der letzte Alt-Ereignisschritt (map -> proposed, revoke -> revoked,
        correct -> confirmed, ...). `None` heisst: nicht ableitbar (unbekannte
        oder nicht aufloesbare Gruppe); dann beginnt das Ereignis die Kette.
        `before` ist der Index des Ereignisses, dessen Vorzustand gesucht ist;
        spaetere Eintraege in `group_events` gehoeren nicht dazu.
        """
        from .page_review import AMBIGUOUS, unit_members
        root = self.lookup.get(group)
        if root is None:
            return None
        # Dieselben Mitglieder wie `review_engine.view` - eine Ableitung fuer
        # Anzeige und Replay (`page_review.unit_members`).
        members, _, warning = unit_members(root, self.lookup, group in self.generation)
        if warning == AMBIGUOUS:
            return None
        ids = [n['id'] for n in members]
        if not ids:
            return None
        # Dieselbe Bindung wie `decision()`/`_snapshot`: eine Entscheidung zaehlt
        # nur, wenn sie an diese Revision, diesen Draft und diesen Knoten gebunden
        # ist. `latest` allein enthaelt auch Eintraege fuer Zellen, deren Digest
        # nicht mehr passt - die sind Anzeige, keine Freigabe.
        approved = []
        for k in ids:
            event = self.decision(self.lookup[k]) if k in self.lookup else None
            approved.append(bool(event and event.get('action') == 'approve'))
        state = 'approved' if all(approved) else 'partial' if any(approved) else 'pending'
        if state == 'pending':
            # Nur bereits angewendete Ereignisse zaehlen: das laufende Ereignis
            # liegt beim Schreiben schon in `group_events`, gehoert aber nicht
            # zum Vorzustand. `touched` schaut ebenfalls nur bis `limit`.
            limit = len(self.history) if before is None else before
            events = [item for item in (self.group_events.get(group) or ())
                      if item[0] < limit and item[1].get('decisions')]
            if events:
                index, latest = events[-1]
                touched = any(e.get('node_id') in ids for e in self.history[index + 1:limit])
                if not touched:
                    state = {'correct': 'confirmed', 'revoke': 'revoked', 'defer': 'deferred',
                             'reopen': 'pending', 'map': 'proposed',
                             'unmap': 'pending'}.get(latest.get('operation'), state)
        return state

    def state_of(self, group):
        """(Zustand, journalisiert?) einer Gruppe."""
        state = self.states.get(group)
        return (state, state is not None)

    def reset_state(self, group):
        """Struktureller Eingriff: die alte Kette gilt fuer diese Gruppe nicht mehr."""
        self.states.pop(group, None)
        self.state_at.pop(group, None)
        self.legacy_groups.add(group)

    def root_of(self, ident):
        """Die Gruppe, zu der ein Knoten gehoert (Tabelle -> Tabellenwurzel usw.)."""
        by = self.lookup
        node = by.get(ident)
        seen = set()
        while node is not None and node['id'] not in seen:
            seen.add(node['id'])
            kind = node.get('kind')
            if kind in ('table_row', 'table_cell'):
                node = by.get(node.get('parent_id'))
                continue
            if kind == 'inline_math':
                parent = by.get(node.get('parent_id'))
                if parent is None:
                    return ident
                if parent.get('kind') == 'table_cell':
                    node = parent
                    continue
                return parent['id']
            return node['id']
        return ident

    @property
    def lookup(self):
        # Der Index haengt nur am aktuellen control-Objekt; replay/insert/page_edit
        # ersetzen es vollstaendig (nie in place). Fuer die Bibliotheksansicht wird
        # der Index je Seite dutzendfach gelesen - ohne Cache war das der zweit-
        # groesste Posten der Ansicht.
        cached = getattr(self, '_lookup_cache', None)
        if cached is not None and cached[0] is self.control:
            return cached[1]
        nodes = self.control.get('nodes')
        result = {n['id']: n for n in nodes if isinstance(n, dict) and isinstance(n.get('id'), str)
                  and n['id']} if isinstance(nodes, list) else {}
        self._lookup_cache = (self.control, result)
        return result

    def node_sha(self, node):
        generation = self.generation.get(node['id'])
        return _sha(_json([generation, node] if generation else node))

    def structure(self, nodes):
        from .structure_projection import ENGINE

        by = self.lookup
        graph = []
        for node in nodes:
            raw = by[node['id']]
            item = {k: raw[k] for k in ('row', 'column', 'shape', 'role', 'level', 'toc_target') if k in raw and (self.page_edits or k in ('row','column','shape'))}
            item.update(id=node['id'], kind=node['kind'], parent_id=raw.get('parent_id'),
                        children=raw.get('children', []), node_sha256=node['node_sha256'],
                        text_sha256=_sha(node['text'].encode('utf-8')), approved=node['approved'],
                        generation_sha256=self.generation.get(node['id']))
            graph.append(item)
        return dict(schema='review-page-structure-1' if self.page_edits else ENGINE if self.generation else 'control-baseline-1',
                    page=self.page, revision=len(self.history), control_sha256=self.control_sha,
                    review_sha256=_sha(_json(self.history)), draft_sha256=self.draft_sha,
                    image_sha256=self.image_sha, nodes=graph, structure_sha256=_sha(_json([
                        self.control_sha, sorted(self.generation.items())])))

    def validate_hierarchy(self, nodes):
        raw = self.control.get('nodes')
        graph = {n['id']: n for n in nodes}
        roots = [n for n in nodes if n['parent_id'] is None]
        if (type(raw) is not list or len(raw) != len(nodes) or len(graph) != len(nodes)
                or len(roots) != 1 or roots[0]['kind'] != 'page'):
            raise _Integrity('Hierarchy: invalid node inventory or page root')
        todo, seen = [roots[0]['id']], set()
        while todo:
            ident = todo.pop()
            if ident in seen:
                raise _Integrity('Hierarchy: repeated node or cycle')
            seen.add(ident)
            children = graph[ident]['children']
            if type(children) is not list or any(type(c) is not str or c not in graph
                                                   or graph[c]['parent_id'] != ident for c in children):
                raise _Integrity('Hierarchy: nonreciprocal child relationship')
            todo.extend(children)
        if len(seen) != len(graph):
            raise _Integrity('Hierarchy: unreachable node')

    def decision(self, node):
        event = self.latest.get(node['id'])
        if (self.reviewable and event and event.get('draft_sha256') == self.draft_sha
                and event.get('image_sha256') == self.image_sha
                and event.get('node_sha256') == self.node_sha(node) and isinstance(event.get('text'), str)):
            return event
        return None

    def bound(self, event):
        return (event.get('control_sha256') == self.control_sha and event.get('draft_sha256') == self.draft_sha
                and event.get('image_sha256') == self.image_sha)

    def insert(self, event, revision):
        from .structure_projection import ENGINE, INSERT, INSERT_FIELDS, insert_row, parse_group, substructure

        required = {'engine', 'action', 'operation', 'page', 'group_id', 'previous_revision', 'review_sha256',
                    'control_sha256', 'draft_sha256', 'image_sha256', 'displayed', 'actor', 'human_confirmed', 'at'}
        if (not required | INSERT_FIELDS <= set(event) <= required | INSERT_FIELDS | _STATE_OPTIONAL or event['engine'] != ENGINE or event['operation'] != INSERT
                or event['action'] != 'engine' or event['page'] != self.page or not self.reviewable
                or type(event['previous_revision']) is not int or event['previous_revision'] != revision
                or event['review_sha256'] != _sha(_json(self.history[:revision])) or not self.bound(event)
                or event['human_confirmed'] is not True or type(event['actor']) is not str
                or not 1 <= len(event['actor'].strip()) <= 128 or type(event['at']) is not str
                or type(event['group_id']) is not str):
            raise ValueError('Invalid structure event or stale evidence / review binding')
        if datetime.fromisoformat(event['at']).utcoffset() != timezone.utc.utcoffset(None):
            raise ValueError('Invalid structure event timestamp')
        by = self.lookup
        root = by.get(event['group_id'])
        if not root or root.get('kind') != 'table':
            raise ValueError('Invalid structure event table')
        members = substructure(root, by)
        ids = [n['id'] for n in members]
        if event['displayed'] != ids:
            raise ValueError('Invalid structure event group members')
        # Carry forward coherent reviewed text, not its approval or source attribution.
        texts = {n['id']: (self.decision(n) or n)['text'] for n in members}
        if parse_group(root, texts[root['id']], by) != texts:
            raise ValueError('Cannot insert into a table with conflicting review text')
        effective = dict(self.control, nodes=[dict(n, text=texts[n['id']]) if n['id'] in texts else n
                                             for n in self.control['nodes']])
        control = insert_row(effective, {k: event[k] for k in INSERT_FIELDS | {'group_id'}})
        lookup = {n['id']: n for n in control['nodes']}
        table = lookup[root['id']]
        affected = substructure(table, lookup)
        if parse_group(table, table['text'], lookup) != {n['id']: n['text'] for n in affected}:
            raise ValueError('Inserted row does not round-trip as a coherent table')

        if any(k in self.used_ids for k in [event['row_id'], *event['cell_ids']]):
            raise ValueError('Structural identifier was already used')
        self.used_ids.update([event['row_id'], *event['cell_ids']])
        self.control = control
        self.control_sha = _sha(_json(control))
        generation = _sha(_json(event))
        for node in affected:
            key = node['id']
            self.generation[key] = generation
            self.original.setdefault(key, node['text'])
            self.latest.pop(key, None)
            self.group_events.pop(key, None)
            if key != event['group_id']:
                self.reset_state(key)

    def page_edit(self, event, index):
        from .page_review import EDIT, edit_unit, semantic_group
        required = {'engine','action','operation','page','group_id','previous_revision','review_sha256',
                    'control_sha256','draft_sha256','image_sha256','actor','human_confirmed','at','unit'}
        if (not required <= set(event) <= required | _STATE_OPTIONAL or event['engine'] != EDIT or event['action'] != 'engine'
                or not self.strict_binding(event,index) or type(event['group_id']) is not str):
            raise ValueError('Stale or malformed page structure event')
        texts = {k: (self.decision(n) or n)['text'] for k,n in self.lookup.items()}
        control, changed, removed = edit_unit(self.control, event, self.used_ids, texts)
        self.control, self.control_sha = control, _sha(_json(control))
        self.used_ids.update(changed)
        self.page_edits = True
        stamp = _sha(_json(event))
        for k in removed:
            self.latest.pop(k, None); self.generation.pop(k, None); self.group_events.pop(k, None)
        for k in changed:
            self.latest.pop(k, None)
            # A semantic role/level change does not move pixels. Keep region assertions
            # whose member set is unchanged; approvals and corrections are stale.
            events = self.group_events.get(k)
            if events:
                members = [n['id'] for n in semantic_group(self.lookup[k], self.lookup)]
                kept = [(i, e) for i, e in events
                        if e.get('operation') in ('map','unmap','hint') and list(e.get('displayed') or []) == members]
                if kept: self.group_events[k] = kept
                else: self.group_events.pop(k, None)
            self.generation[k]=stamp
        for k in [k for k in set(removed) | set(changed) if k != event['group_id']]:
            # Ein Rollen-/Ebenenwechsel bricht die alte Zustandskette dieser Gruppe.
            self.reset_state(k)
        for n in self.lookup.values():
            self.original.setdefault(n['id'],n['text'])

    def strict_binding(self, event, index):
        return (self.reviewable and event.get('page') == self.page and self.bound(event)
                and type(event.get('previous_revision')) is int and event['previous_revision'] == index
                and event.get('review_sha256') == _sha(_json(self.history[:index]))
                and event.get('human_confirmed') is True and type(event.get('actor')) is str
                and 1 <= len(event['actor'].strip()) <= 128 and type(event.get('at')) is str
                and datetime.fromisoformat(event['at']).utcoffset() == timezone.utc.utcoffset(None))

    def replay(self):
        for index, event in enumerate(self.history):
            self.apply(index, event)

    def apply_candidate(self, event, base_history):
        """Ergaenzten Stand replayen, bevor etwas veroeffentlicht wird (Commit-Gate).

        Derselbe Code wie der Reader (`apply`); scheitert er, ist der Commit 422 und
        nichts wird geschrieben. `base_history` ist der Verlauf, auf dem das Ereignis
        gebaut wurde: weicht der aktuelle Verlauf davon ab, verlor der Commit das
        Rennen um dieselbe Revision (409, wie der CAS-Check).
        """
        try:
            if self.history != base_history:
                raise _Problem(409, 'Evidence changed')
            self.apply(len(self.history), event)
        except (ValueError, _Integrity) as exc:
            raise _Problem(422, 'Ereignis liesse sich nach dem Veroeffentlichen nicht replayen: %s' % exc) from exc

    def apply(self, index, event):
        from .page_review import EDIT, BATCH
        if event.get('engine') == EDIT:
            self.page_edit(event, index)
            if 'state_after' in event:
                self._journal_state(event, index)
        elif event.get('engine') == BATCH:
            fields = {'engine','action','operation','page','previous_revision','review_sha256','control_sha256',
                      'draft_sha256','image_sha256','actor','human_confirmed','at','items'}
            items = event.get('items')
            if (not fields <= set(event) <= fields | _STATE_OPTIONAL
                    or event['action'] != 'engine' or event['operation'] != 'approve_units'
                    or not self.strict_binding(event,index) or type(items) is not list or not 1 <= len(items) <= 12):
                raise ValueError('Invalid or stale page batch')
            self._journal_batch(event, items, index)
            seen = set()
            for item in items:
                if (type(item) is not dict or item.get('engine') != _GROUP_ENGINE or item.get('operation') != 'map_approve'
                        or type(item.get('group_id')) is not str or item['group_id'] in seen
                        or item.get('actor') != event['actor']):
                    raise ValueError('Invalid or duplicate batch group')
                seen.add(item['group_id'])
                self.replay_event(index, item, strict=True)
        else:
            self.replay_event(index, event)

    def _journal_batch(self, event, items, index):
        """Aeussere Batch-Kette gegen dieselbe Tabelle pruefen wie die Einzelschritte.

        Ohne Zustandsfelder (Altbestand) passiert nichts. Mit Zustandsfeldern gilt:
        `state_scope='event'` -> jedes Item traegt exakt die gemeinsame Kette;
        `state_scope='per_item'` -> der Platzhalter `previous_state` ist das erste Item,
        das Ereignis selbst behauptet keinen Wechsel. Die Ketten der Items prueft
        `replay_event` danach einzeln (`_journal_state`).
        """
        from .review_gate import check_state_fields
        where = 'Sammelereignis %d' % (index + 1)
        if 'state_after' not in event:
            if any('state_after' in item for item in items):
                raise _Integrity('Journalzustand inkonsistent (%s): Items mit, Sammelereignis ohne Zustand' % where)
            return
        try:
            check_state_fields(event, 'map_approve')
        except _Problem as exc:
            raise _Integrity('Journalzustand inkonsistent (%s): %s' % (where, exc)) from exc
        scope = event.get('state_scope')
        if scope not in ('event', 'per_item'):
            raise _Integrity('Journalzustand inkonsistent (%s): state_scope %r' % (where, scope))
        if any('state_after' not in item for item in items):
            raise _Integrity('Journalzustand inkonsistent (%s): Item ohne Zustandsfelder' % where)
        if scope == 'event':
            shared = (event['previous_state'], list(event['transitions']), event['state_after'])
            for item in items:
                if (item.get('previous_state'), list(item.get('transitions') or []), item.get('state_after')) != shared:
                    raise _Integrity('Journalzustand inkonsistent (%s): Item weicht vom gemeinsamen Zustand ab' % where)
        elif event['previous_state'] != items[0].get('previous_state'):
            raise _Integrity('Journalzustand inkonsistent (%s): Platzhalter previous_state %r' % (where, event['previous_state']))


    def _journal_state(self, event, index):
        """Zustandsfelder eines Ereignisses gegen die Journal-Kette pruefen.

        Dieselbe Pruefung wie beim Schreiben (`check_state_fields`): leere Kette
        ohne Zustandswechsel, direkte Freigabe aus `pending` nur mit Quittung,
        `transitions[]` genau die Tabellenfolge.
        """
        from .review_gate import check_state_fields, expected_transitions

        try:
            check_state_fields(event, event.get('operation'))
        except _Problem as exc:
            raise _Integrity('Journalzustand inkonsistent (Ereignis %d): %s'
                             % (index + 1, exc)) from exc
        expected = expected_transitions(event.get('operation'), event.get('previous_state'))
        self._advance(event.get('group_id'), event.get('previous_state'), event.get('state_after'),
                      'Ereignis %d' % (index + 1), expected=expected, index=index)

    def replay_event(self, index, event, strict=False):
        from .structure_projection import ENGINE, CORRECTION_ENGINE, apply_corrections, substructure
        from .page_review import semantic_group
        from .regions import bbox_ok
        version = event.get('engine')
        if version == ENGINE:
            self.insert(event, index)
            if 'state_after' in event:
                self._journal_state(event, index)
        elif version == CORRECTION_ENGINE:
            apply_corrections(self, index, event)
        elif version == _GROUP_ENGINE:
            if event.get('operation') not in _GROUP_OPERATIONS:
                raise ValueError('Unsupported review operation')
            group = event.get('group_id')
            decisions = event.get('decisions', [])
            if (type(group) is not str or type(decisions) is not list
                    or any(type(d) is not dict or type(d.get('node_id')) is not str for d in decisions)):
                raise ValueError('Invalid group review event')
            bound = self.bound(event)
            if self.generation and not bound:
                raise ValueError('Group decision has stale structure binding')
            if strict or group in self.generation or any(d['node_id'] in self.generation for d in decisions):
                by = self.lookup
                root = by.get(group)
                if root is None or (not strict and group not in self.generation):
                    raise ValueError('Decision outside its structural group')
                if strict and (not self.strict_binding(event,index) or not bbox_ok(event.get('bbox'), *self.control['size_px'])
                               or root['kind'] in ('page','list','table_row','table_cell','inline_math')
                               or type(event.get('reason')) is not str or not event['reason'].strip()):
                    raise ValueError('Batch lacks valid source or review binding')
                group_nodes = semantic_group(root, by) if root['kind'] in ('heading','paragraph','caption','list_item','table') else [root]
                # Legacy section heading receipts excluded section descendants and inline children.
                if strict and root['kind']=='heading' and group not in self.generation and len(substructure(root,by)) != len(group_nodes):
                    group_nodes = [root]
                ids = [n['id'] for n in group_nodes]
                op = event['operation']
                # Ehrliche Entscheidungsnamen (neues Schema) plus Altnamen, die
                # fruere Schreiber fuer Nicht-Freigaben benutzt haben.
                actions = DECISION_ACTIONS.get(op, ('revoke',))
                action = 'approve' if op in ('approve', 'map_approve') else op
                if (event.get('displayed') != ids or [d['node_id'] for d in decisions] != (ids if op != 'hint' else [])
                        or any(d.get('action') not in actions or d.get('node_sha256') != self.node_sha(by[d['node_id']])
                               or d.get('draft_sha256') != self.draft_sha or d.get('image_sha256') != self.image_sha
                               or d.get('group_id') != group for d in decisions)):
                    raise ValueError('Group decision does not match projected members')
                if event.get('schema') and decisions:
                    # Derselbe Vertrag wie beim Schreiben (review_gate.DERIVED_OPERATIONS).
                    from .review_gate import DERIVED_OPERATIONS
                    if op in DERIVED_OPERATIONS:
                        # Nicht-menschliche Zustandswechsel behaupten keine Freigabe.
                        if any(d.get('human_confirmed') is not False for d in decisions):
                            raise ValueError('State change claims a human decision')
                    elif any(d.get('human_confirmed') is not True for d in decisions):
                        raise ValueError('Human decision lacks confirmation')
                if action == 'approve' and (
                        event.get('action') != 'engine' or event.get('human_confirmed') is not True
                        or type(event.get('actor')) is not str or not 1 <= len(event['actor'].strip()) <= 128
                        or type(event.get('previous_revision')) is not int or event['previous_revision'] != index
                        or event.get('review_sha256') != _sha(_json(self.history[:index]))
                        or any(d.get('human_confirmed') is not True or d.get('actor') != event['actor']
                               or d.get('at') != event.get('at')
                               or d.get('text') != (self.decision(by[d['node_id']]) or by[d['node_id']])['text']
                               for d in decisions)):
                    raise ValueError('Missing current human approval for changed structure')
            if bound:
                self.group_events.setdefault(group, []).append((index, event))
                if 'state_after' in event:
                    self._journal_state(event, index)
                else:
                    self.legacy_groups.add(group)
            else:
                # Never resurrect a superseded legacy approval after evidence drift.
                decisions = [dict(d, draft_sha256=None) for d in decisions]
            self.latest.update((d['node_id'], d) for d in decisions)
        elif ('engine' in event or 'operation' in event or event.get('action') not in ('approve', 'correct', 'revoke')
              or type(event.get('node_id')) is not str):
            raise ValueError('Unsupported review engine version or legacy event')
        else:
            if event['node_id'] in self.generation or event['node_id'] in self.used_ids - self.lookup.keys():
                raise ValueError('Legacy decision cannot target a structurally changed table')
            self.latest[event['node_id']] = event


_TIMING_SCHEMA = 'review-timing-1'
_TIMING_MAX_SESSIONS = 200


def _merge_timing(path, page, session, active_ms, wall_ms):
    """Verdichtet kumulative Sitzungszeiten; eine Sitzung zaehlt mit ihrem Maximum.

    Getrennt gehalten werden aktive Zeit (Client misst nur bei sichtbarem Fenster und
    ohne Leerlauf) und Gesamtzeit; die Differenz sind Pausen.
    """
    now = datetime.now(timezone.utc).isoformat()
    data = {}
    if path.is_file():
        try:
            loaded = _decode(path.read_bytes())
        except (ValueError, OSError):
            loaded = None
        data = loaded if isinstance(loaded, dict) else {}
    sessions = data.get('sessions') if isinstance(data.get('sessions'), dict) else {}
    previous = sessions.get(session) if isinstance(sessions.get(session), dict) else {}
    sessions[session] = dict(active_ms=max(int(previous.get('active_ms') or 0), active_ms),
                             wall_ms=max(int(previous.get('wall_ms') or 0), wall_ms),
                             beats=int(previous.get('beats') or 0) + 1,
                             first_at=previous.get('first_at') or now,
                             updated_at=now)
    if len(sessions) > _TIMING_MAX_SESSIONS:
        keep = sorted(sessions.items(), key=lambda item: item[1].get('updated_at') or '')[-_TIMING_MAX_SESSIONS:]
        sessions = dict(keep)
    total_active = sum(int(entry.get('active_ms') or 0) for entry in sessions.values())
    total_wall = sum(int(entry.get('wall_ms') or 0) for entry in sessions.values())
    merged = dict(schema=_TIMING_SCHEMA, page=page, updated_at=now, sessions=sessions,
                  active_ms=total_active, wall_ms=total_wall,
                  pauses_ms=max(0, total_wall - total_active), session_count=len(sessions))
    path.parent.mkdir(parents=True, exist_ok=True)
    scratch = path.with_name(path.name + '.tmp')
    scratch.write_bytes(_json(merged))
    os.replace(scratch, path)
    return dict(active_ms=total_active, wall_ms=total_wall, pauses_ms=merged['pauses_ms'],
                session_count=len(sessions))


class _Run:
    def __init__(self, run):
        self.path = Path(run).resolve(strict=True)
        raw = _read(self.path, 'document.json') if self.path.is_dir() else None
        if raw is None:
            raise ValueError('Expected one v4 run directory with document.json')
        self.document = _decode(raw)

    def pages(self):
        return sorted((p.name for p in self.path.iterdir()
                       if re.fullmatch(_PAGE, p.name) and _plain(p, folder=True)),
                      key=lambda page: (int(page[1:]), page))

    def snapshot(self, page):
        snapshot, md, _ = self._snapshot(page)
        return snapshot, md

    def _snapshot(self, page, candidate=None, base_history=None):
        run = self.path
        if not _plain(run / page, folder=True):
            raise _Problem(404, 'Page not found.')
        raw = _read(run, page, 'draft', 'record.json')
        md = _read(run, page, 'draft', 'page.md')
        record = _object(raw)
        draft = _text(md)
        text = record.get('text')
        image = _image(run, page)
        image_sha = _sha(image) if image is not None else None
        draft_sha = _sha(_json([_sha(raw), _sha(md)])) if raw is not None and md is not None else None
        reviewable = (record.get('success') is True and draft is not None and bool(draft.strip())
                      and draft == text and image_sha is not None and image_sha == record.get('image_sha256'))
        control = _object(_read(run, page, 'control', 'result.json'), where='control/result.json')
        if control:
            # Ein control/result.json ohne Seitenbindung und Knoteninventar ist
            # kein Pruefgrund, sondern ein Schaden: frueher wurde daraus eine
            # leere, "reviewbare" Seite. Fehlt die Datei ganz, bleibt die Seite
            # schlicht nicht reviewbar (Altbestand).
            if not isinstance(control.get('page_ref'), dict) or not isinstance(control.get('nodes'), list):
                raise _Integrity('control/result.json ohne page_ref oder nodes')
        ref = control.get('page_ref')
        if ('draft_sha256' in control and (md is None or _sha(md) != control['draft_sha256'])) or (
                'page_ref' in control and (not isinstance(ref, dict)
                or ref.get('render_sha256') != image_sha or ref.get('physical') != int(page[1:])
                or ('document_id' in self.document and ref.get('document_sha256') != self.document['document_id']))):
            # The v4 analyzer supplies these bindings; keep stale control evidence out of review.
            control = {}
            reviewable = False
        if control.get('render_bound') is False:
            reviewable = False
        history = _events(run, page)
        revision = len(history)
        projection = _Projection(page, control, draft_sha, image_sha, reviewable, history)
        projection.replay()
        if candidate is not None:
            # Commit-Gate: der ergaenzte Stand muss replaybar sein, bevor etwas
            # veroeffentlicht wird (review_engine._publish schreibt sonst nichts).
            projection.apply_candidate(candidate, base_history)
        control = projection.control
        raw_nodes = control.get('nodes')
        candidates = [n for n in raw_nodes if isinstance(n, dict) and isinstance(n.get('id'), str)
                      and n['id']] if isinstance(raw_nodes, list) else []
        counts = Counter(n['id'] for n in candidates)
        nodes = []
        for node in candidates:
            ident = node['id']
            # Doppelte Ids und Nicht-Text-Knoten sind Bestandsschaeden. Frueher
            # fielen sie still aus der Seite; jetzt bricht die Ansicht ab (500).
            if counts[ident] != 1:
                raise _Integrity('Doppelte Strukturknoten-Id %r' % (ident,))
            if not isinstance(node.get('text'), str):
                raise _Integrity('Strukturknoten %r ohne Text' % (ident,))
            try:
                node_sha = projection.node_sha(node)
            except (ValueError, RecursionError) as exc:
                raise _Integrity('Strukturknoten %r nicht projizierbar: %s' % (ident, exc)) from exc
            event = projection.decision(node)
            # Die Freigabe folgt dem Journalzustand der Gruppe, nicht dem
            # Entscheidungsfeld: ein `approved`-Flag ist Anzeige, keine Wahrheit.
            group_state, journaled = projection.state_of(projection.root_of(ident))
            if not journaled:
                approved = event is not None and event.get('action') == 'approve'
            elif group_state == 'approved':
                approved = True
            elif group_state == 'partial':
                approved = event is not None and event.get('action') == 'approve'
            else:
                approved = False
            nodes.append(dict(id=ident, kind=node.get('kind'), bbox=node.get('bbox'),
                              original=projection.original[ident], text=event['text'] if event else node['text'],
                              node_sha256=node_sha, revision=revision, approved=approved,
                              approval=event if approved else None))
        hints = control.get('hints')
        hints = [h for h in hints if isinstance(h, dict)] if isinstance(hints, list) else []
        return (dict(id=page, reviewable=reviewable, draft_sha256=draft_sha,
                     image_sha256=image_sha, image_url=f'/api/pages/{page}/image/{image_sha}' if image_sha else None,
                     draft=draft if draft is not None else text if isinstance(text, str) else None,
                     hints=hints, size_px=control.get('size_px') if control.get('render_bound') is not False else None,
                     nodes=nodes, history=history, structure=projection.structure(nodes)), md, projection)

    def decide(self, page, data):
        """Einzelknoten-Entscheid - nur fuer Seiten ohne Gruppenprotokoll.

        Die Route ist seit Runde 4 gegated: `check_route` zuerst (unbekannte
        Aktion = 422), dann `check_confirmation` mit der Zustandstabelle. Auf
        Seiten mit Gruppenprotokoll ist dieser Weg gesperrt (409): ein
        Einzelknoten darf keine Gruppenfreigabe ohne Gruppenereignis schreiben
        (genau das war der d0007-Bypass).
        """
        from .review_gate import check_confirmation, check_route

        action = data.get('action')
        check_route('/api/pages/*/review', ('%s_node' % action) if action in _LEGACY_NODE else action)
        node_id = data.get('node_id')
        required = {'action', 'node_id', 'node_sha256', 'draft_sha256', 'revision'}
        if action == 'correct':
            required.add('text')
        if (action not in ('correct', 'approve', 'revoke') or set(data) != required or
                not isinstance(node_id, str) or type(data['revision']) is not int):
            raise _Problem(400, 'Invalid item decision.')
        snap, _, projection = self._snapshot(page)
        raw_nodes = projection.control.get('nodes') or []
        if any(isinstance(n, dict) and n.get('kind') == 'page' for n in raw_nodes):
            raise _Problem(409, 'Use the structural group review endpoint (Gruppenendpunkt).')
        if node_id in projection.generation:
            raise _Problem(409, 'Use the structural group review endpoint.')
        node = next((n for n in snap['nodes'] if n['id'] == node_id), None)
        if not snap['reviewable'] or not node or any((
                data['draft_sha256'] != snap['draft_sha256'],
                data['node_sha256'] != node['node_sha256'], data['revision'] != node['revision'])):
            raise _Problem(409, 'Evidence or review changed. Reload before making a decision.')
        check_confirmation({'state': 'approved' if node['approved'] else 'pending'},
                           '%s_node' % action, bbox=node.get('bbox'), origin=None, region=False)
        text = data['text'] if action == 'correct' else node['text']
        if action == 'correct':
            control = _object(_read(self.path, page, 'control', 'result.json'))
            structural = {n.get('id'): n for n in control.get('nodes', [])}
            raw_node = structural.get(node_id, {})
            parent = structural.get(raw_node.get('parent_id'), {})
            if raw_node.get('children') or parent.get('kind') in ('paragraph', 'table_row', 'table_cell'):
                raise _Problem(409, 'Use the structural group correction endpoint.')
        if not isinstance(text, str) or (action == 'approve' and not text.strip()):
            raise _Problem(400, 'Approval requires nonempty text; corrections must be text.')
        try:
            text.encode('utf-8')
        except UnicodeError as exc:
            raise _Problem(400, 'Text must be valid Unicode.') from exc
        if (action == 'correct' and text == node['text']) or (action == 'approve' and node['approved']) or (
                action == 'revoke' and not node['approved']):
            raise _Problem(409, 'This decision would not change the current review.')
        # Ehrlich: dieser alte Pfad hat weder einen Actor noch eine bestaetigte
        # Quittung. Das Ereignis behauptet deshalb keine menschliche Bestaetigung
        # und wird beim Lesen/Export als `legacy_assignment` gekennzeichnet.
        event = dict(action=action, node_id=node_id, draft_sha256=snap['draft_sha256'],
                     node_sha256=node['node_sha256'], image_sha256=snap['image_sha256'],
                     previous_text=node['text'], text=text, schema='legacy-node-decision',
                     actor=None, human_confirmed=False, region_origin=None,
                     cause=dict(kind='legacy_unattested_node_decision', operation=action),
                     at=datetime.now(timezone.utc).isoformat())
        if len(_json(event)) > 2 * _MAX_REQUEST:
            raise _Problem(413, 'Review item is too large.')
        _append(self.path, page, node['revision'], event)
        return event

    def timing_path(self, page):
        """Ablage der Review-Zeitmessung - ausserhalb des Nachweis-Baums.

        Der Run selbst bleibt unveraendert (keine neuen Dateien im Review-Verzeichnis,
        damit Snapshot-Pins stabil bleiben). Standard: <qualitaetsordner>/review-timing/<run>/<seite>.json,
        ueber SCIENCEPDF_TIMING_ROOT umlenkbar.
        """
        root = os.environ.get('SCIENCEPDF_TIMING_ROOT')
        base = Path(root) if root else self.path.parent.parent / 'review-timing'
        return base / self.path.name / f'{page}.json'

    def record_timing(self, page, data):
        """Nimmt eine kumulative Zeitmeldung der Sitzung entgegen und verdichtet sie.

        Eingabefehler sind `_BadRequest` (400 mit Text): `ValueError` ist fuer
        Bestandsfehler reserviert und wuerde sonst als 500 ohne Text enden.
        """
        if not isinstance(data, dict) or set(data) != {'session_id', 'active_ms', 'wall_ms'}:
            raise _BadRequest('Zeitmeldung braucht genau session_id, active_ms, wall_ms.')
        session = data.get('session_id')
        if not isinstance(session, str) or not re.fullmatch(r'[0-9a-f]{8,32}', session):
            raise _BadRequest('Ungueltige Sitzungs-ID.')
        values = {}
        for key in ('active_ms', 'wall_ms'):
            value = data.get(key)
            if type(value) is not int or not 0 <= value <= 86_400_000:
                raise _BadRequest('Ungueltige Zeitangabe.')
            values[key] = value
        if values['active_ms'] > values['wall_ms'] + 5000:
            raise _BadRequest('Aktive Zeit groesser als Gesamtzeit.')
        return _merge_timing(self.timing_path(page), page, session, values['active_ms'], values['wall_ms'])


def export(run, target):
    """Publish a fresh export directory; verified JSON contains approved nodes only.

    Drafts retain original Markdown bytes when available. The manifest records their
    provenance and is not an assertion of verification. Existing targets are refused.
    """
    source = _Run(run)
    target = Path(target).absolute()
    if os.path.lexists(target):
        raise FileExistsError(target)
    target = target.resolve()
    if target.is_relative_to(source.path):
        raise ValueError('Export target must be outside the run')
    with tempfile.TemporaryDirectory(prefix='.sciencepdf-export-', dir=target.parent) as scratch:
        out = Path(scratch) / 'snapshot'
        (out / 'drafts').mkdir(parents=True)
        (out / 'verified').mkdir()
        index = []
        for page in source.pages():
            snap, md = source.snapshot(page)
            draft_path = f'drafts/{page}.md' if md is not None else None
            if draft_path:
                (out / draft_path).write_bytes(md)
            items = [dict(node_id=n['id'], kind=n['kind'], text=n['text'],
                          draft_sha256=snap['draft_sha256'], node_sha256=n['node_sha256'],
                          image_sha256=snap['image_sha256'], approved_at=n['approval']['at'],
                          # Altbestand bleibt lesbar, wird aber nicht als menschlich
                          # bestaetigte Freigabe ausgegeben.
                          legacy_assignment=(n['approval'].get('human_confirmed') is not True))
                     for n in snap['nodes'] if n['approved']]
            verified_path = f'verified/{page}.json' if items else None
            verified_markdown = f'verified/{page}.md' if items else None
            if verified_path:
                (out / verified_path).write_bytes(_json(dict(page=page, items=items)))
                provenance = _json(dict(document_id=source.document.get('document_id'), physical=int(page[1:]),
                                        version=source.document.get('version'), image_sha256=snap['image_sha256'])).decode('utf8')
                lines = [f'# Verifizierte Inhalte – PDF-Seite {int(page[1:])}', '', '```json', provenance.strip(), '```', '']
                for item in items:
                    # Preserve approved math and prose; do not emit live HTML tags or embeds.
                    text = re.sub(r'<(?=[A-Za-z!/])', '&lt;', item['text']).replace('![', r'\![')
                    lines.extend([f"## Inhalt `{item['node_sha256']}`", '', text, ''])
                (out / verified_markdown).write_text('\n'.join(lines), encoding='utf8', newline='\n')
            index.append(dict(page=page, draft=draft_path, draft_sha256=snap['draft_sha256'],
                              verified=verified_path, verified_markdown=verified_markdown, approved_items=len(items)))
        (out / 'manifest.json').write_bytes(_json(dict(schema=1, document=source.document, pages=index)))
        if os.path.lexists(target):
            raise FileExistsError(target)
        out.rename(target)
    return target


class _Handler(BaseHTTPRequestHandler):
    def setup(self):
        self.request.settimeout(10)
        super().setup()

    def log_message(self, *_):
        pass

    def _send(self, status, payload, content_type='application/json; charset=utf-8'):
        self.send_response(status)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(payload)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Content-Security-Policy', self.server.csp)
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Referrer-Policy', 'no-referrer')
        self.send_header('Cross-Origin-Resource-Policy', 'same-origin')
        self.send_header('X-Frame-Options', 'DENY')
        self.end_headers()
        self.wfile.write(payload)

    def _handle(self, post=False):
        try:
            self._dispatch(post)
        except _Problem as exc:
            # Ab 500 ist der Text intern (Bestand, Pfade, Replaydetails): der Client
            # bekommt eine feste Meldung, der Vorfall landet im Log.
            if exc.status >= 500:
                traceback.print_exc()
                self._send(exc.status, _json({'error': _SERVER_ERROR}))
            else:
                self._send(exc.status, _json({'error': str(exc)}))
        except (ConnectionError, TimeoutError):
            self.close_connection = True
        except (ValueError, OSError, KeyError, RecursionError) as exc:
            # Eine abgelehnte Anfrage sagt das selbst (status 4xx, mit Text);
            # alles andere ist Programm- oder Bestandsfehler: 500 ohne internen Text.
            status = getattr(exc, 'status', None)
            if isinstance(status, int) and 400 <= status < 500:
                self._send(status, _json({'error': str(exc)}))
                return
            traceback.print_exc()
            self._send(500, _json({'error': _SERVER_ERROR}))

    def _dispatch(self, post):
        origin = self.headers.get_all('Origin')
        if self.headers.get_all('Host') != [self.server.host] or (
                (post or origin is not None) and origin != [f'http://{self.server.host}']):
            raise _Problem(403, 'Only same-origin requests to the loopback address are allowed.')
        # BaseHTTPRequestHandler normalizes leading //; only match the original request target.
        path = self.requestline.split()[1]
        match = _ROUTE.fullmatch(path)
        source = self.server.source
        if not post and path == '/':
            self._send(200, self.server.html, 'text/html; charset=utf-8')
        elif not post and path == '/api/pages':
            pages = []
            for page in source.pages():
                control = _object(_read(source.path, page, 'control', 'result.json'))
                hints = control.get('hints')
                types = sorted({h['type'] for h in hints if isinstance(h, dict) and isinstance(h.get('type'), str)}) if isinstance(hints, list) else []
                status = _object(_read(source.path, page, 'status.json')).get('status')
                pages.append(dict(id=page, status=status, hint_types=types,
                                  has_hints=isinstance(hints, list) and bool(hints)))
            document = {k: source.document[k] for k in ('title', 'document_id', 'page_count') if k in source.document}
            self._send(200, _json(dict(pages=pages, document=document, review_token=self.server.token)))
        elif match:
            page, route = match.groups()
            if post and route in ('review', 'engine', 'time'):
                tokens = self.headers.get_all('X-Review-Token', [])
                if len(tokens) != 1 or not hmac.compare_digest(tokens[0].encode('latin-1'), self.server.token.encode('ascii')):
                    raise _Problem(403, 'Invalid review token. Reload the review page.')
                if self.headers.get_content_type() != 'application/json':
                    raise _Problem(415, 'Use application/json.')
                lengths = self.headers.get_all('Content-Length', [])
                if (self.headers.get('Transfer-Encoding') is not None or len(lengths) != 1 or
                        not re.fullmatch(r'[0-9]{1,9}', lengths[0])):
                    raise _Problem(400, 'Invalid request length.')
                size = int(lengths[0])
                if size > _MAX_REQUEST:
                    raise _Problem(413, 'Review request is too large.')
                try:
                    data = _decode(self.rfile.read(size))
                except (ValueError, UnicodeError, RecursionError) as exc:
                    raise _Problem(400, 'Invalid JSON body.') from exc
                if route == 'time':
                    try:
                        self._send(200, _json(source.record_timing(page, data)))
                    except ValueError as exc:
                        raise _Problem(400, str(exc)) from exc
                else:
                    self._send(200, _json(source.act(page, data, route='/api/pages/*/engine')
                                          if route == 'engine' else source.decide(page, data)))
            elif not post and route == 'engine':
                self._send(200, _json(source.view(page)))
            elif not post and route is None:
                snap, _ = source.snapshot(page)
                snap['alternative'] = _excerpt(source.path, page, 'alternative')
                snap['crop'] = _excerpt(source.path, page, 'crop')
                self._send(200, _json(snap))
            elif not post and route and route.startswith('image/'):
                png = _image(source.path, page)
                if png is None or _sha(png) != route.split('/')[1]:
                    raise _Problem(404, 'Image missing or changed. Reload the page.')
                self._send(200, png, 'image/png')
            else:
                raise _Problem(404, 'Not found.')
        elif not post and path == '/api/statistics':
            self._send(200, _json(source.statistics()))
        else:
            raise _Problem(404, 'Not found.')

    def do_GET(self):
        self._handle()

    def do_POST(self):
        self._handle(post=True)


def _delivered_offers(run):
    """Angebotene Geometrie fuer den ausgelieferten Gruppen-Server.

    Lazy import: `q2f` importiert `web`, ein Modulimport an dieser Stelle waere ein
    Zyklus. Der Import scheitert nur, wenn der Quellenvergleich in dieser
    Installation nicht verfuegbar ist; dann bleibt der Provider `None` und jede
    Regionsfreigabe ist 503 (fail-closed) statt still als unabhaengig durchzugehen.
    """
    try:
        from .q2f import run_offers
    except Exception:  # pragma: no cover - nur bei kaputter Installation
        traceback.print_exc()
        return None
    try:
        return run_offers(run)
    except Exception:  # pragma: no cover - nur bei kaputter Installation
        traceback.print_exc()
        return None


def _server(run, port):
    from .review_engine import ReviewEngine
    # Ohne Angebotsvergleich ist die Koinzidenzpruefung nicht moeglich; der
    # ausgelieferte Server darf dann nicht freigeben (frueher: map->confirm->approve
    # akzeptierte die angebotene Huelle, weil der Engine ohne Provider gebaut wurde).
    source = ReviewEngine(run, offers=_delivered_offers(run))
    # Normalize newlines as the HTML parser does before computing inline CSP hashes.
    html = Path(__file__).with_name('web.html').read_text(encoding='utf-8').encode('utf-8')

    def directive(tag):
        body, = re.findall(rb'<' + tag.encode() + rb'>(.*?)</' + tag.encode() + rb'>', html, re.DOTALL)
        digest = base64.b64encode(hashlib.sha256(body).digest()).decode('ascii')
        return f"{tag}-src 'sha256-{digest}'"

    csp = "; ".join(("default-src 'none'", directive('script'), directive('style'),
                     "img-src 'self'", "connect-src 'self'", "base-uri 'none'",
                     "form-action 'none'", "frame-ancestors 'none'", "object-src 'none'"))
    server = ThreadingHTTPServer(('127.0.0.1', port), _Handler)
    server.host = f'127.0.0.1:{server.server_port}'
    server.token = secrets.token_urlsafe(32)
    server.source, server.html, server.csp = source, html, csp
    return server


def serve(run, port):
    """Serve one run on IPv4 loopback until interrupted."""
    with _server(run, port) as server:
        print(f'Open http://{server.host}/ to review this run.', flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
