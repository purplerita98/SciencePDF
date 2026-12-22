"""Additive, immutable single-event review transactions over the v4 review log."""
import hashlib,hmac,json,math,re,secrets,threading,time
from collections import Counter
from datetime import datetime,timezone
from pathlib import Path
from . import web
from .structure_projection import (ENGINE as STRUCTURE_ENGINE, INSERT, CORRECTION_ENGINE,
                                   CORRECT_UNITS, apply_corrections, parse_group, substructure)
from .regions import bbox_ok,enclosing_box
from .page_review import AMBIGUOUS, EDIT, BATCH, parse_unit, unit_members

VERSION='review-groups-1'
def problem(code,message): raise web._Problem(code,message)
def digest(value): return web._sha(web._json(value))


def journal_fields(event, *, previous, chain, cause, transition=None):
    """Die Pflichtfelder eines Gruppenereignisses - eine Stelle fuer ALLE Schreiber.

    Runde 4 verlangt `schema`, `cause`, `transition`/`transitions`,
    `previous_state`, `state_after` (plus `actor`/`human_confirmed`) in jedem
    Ereignis. Der Sammelpfad (/api/page-batch) und die Korrekturroute setzten
    diese Felder am Ereignis selbst nicht; der Reader verweigerte danach die
    Seite (500 nach dem Commit). Darum bauen alle Schreiber ihre
    Zustandsfelder hier. `chain` ist `transitions`; ein leerer Uebergang
    (`hint`, Strukturedit ohne Zustandswechsel) behaelt den Zustand.
    """
    event['schema'] = EVENT_SCHEMA
    event['previous_state'] = previous
    event['state_after'] = chain[-1] if chain else previous
    event['transitions'] = list(chain)
    event['cause'] = cause
    if transition is not None:
        event['transition'] = transition
    return event


# Alle Freigabe- und Korrekturpruefungen liegen in review_gate; hier stehen nur
# die Importe, damit bestehende Aufrufer (q2g, Tests) unveraendert weiterlaufen.
from .review_gate import (DERIVED_OPERATIONS, EVENT_SCHEMA, REGION_EDGE_TOLERANCE_PX, REGION_IOU_MIN,
                          REGION_ORIGINS, INDEPENDENT_ORIGINS, TRANSITIONS as EDITABLE_STATES,
                          check_confirmation, check_origin, check_reason, check_route,
                          check_transition, check_attestation, editable as _gate_editable,
                          expected_transitions, origin_of_claim, ORIGIN_BY_PROPOSAL, ATTESTED_ORIGIN,
                          ATTESTED_ORIGINS, matching_offered, region_coincident, region_iou,
                          reject_offered, transition_of)

def editable(group,action):
    """Zustandssperre aus der Übergangstabelle (eine Stelle: review_gate)."""
    return _gate_editable(group, action)

# Ursachennamen: das Journal benennt die Tat, auch wenn sie keine Freigabe ist.
CAUSES={'approve':'human_approval','map_approve':'human_approval','confirm':'human_confirmation',
        'correct':'human_correction','revoke':'human_revoke','defer':'human_defer','reopen':'human_reopen',
        'map':'human_proposal','unmap':'human_unmap','hint':'human_hint'}
# Entscheidungsnamen je Operation (Plan B Runde 4): Nicht-Freigaben heissen, was sie sind.
DECISION_NAMES={'approve':'approve','map_approve':'approve','confirm':'confirm','correct':'correct',
                'revoke':'revoke','map':'proposal','unmap':'unmapped','defer':'deferred','reopen':'proposal'}

# --- Integritaetspruefung je Anfrage memoisiert ---------------------------
_CHECKED=threading.local()

def _artifact_stamp(root):
    """Billiger Fingerabdruck der Pruefartefakte (Verzeichniszeiten, Ereigniszahl).

    collect_checked hasht PDF und jede Seitendatei; die Memoisierung muss nur
    merken, dass sich der unveraenderliche Artefaktsatz geaendert hat."""
    root=Path(root);marks=[]
    try:pages=sorted(entry for entry in root.iterdir() if re.fullmatch(r'p[0-9]{6}',entry.name))
    except OSError:return None  # kein Fingerabdruck: nie aus dem Cache bedienen
    for page in pages:
        try:marks.append((page.name,page.stat().st_mtime_ns))
        except OSError:marks.append((page.name,None))
        review=root/'review'/page.name
        try:marks.append(('review',page.name,review.stat().st_mtime_ns,len(list(review.iterdir()))))
        except OSError:marks.append(('review',page.name,None,0))
    return tuple(marks)

def checked(run):
    """q2e.collect_checked, memoisiert per Anfrage (Run + Artefakt-Fingerabdruck)."""
    from . import q2e
    key=str(Path(run).resolve());stamp=_artifact_stamp(key)
    hit=getattr(_CHECKED,'packs',{}).get(key)
    if stamp is not None and hit and hit[0]==stamp:return hit[1]
    pack=q2e.collect_checked(key)
    _CHECKED.packs={key:(stamp,pack)}
    return pack

def reset_checked():
    """q2f setzt das je Anfrage zurueck; der Fingerabdruck bleibt die Sicherung."""
    _CHECKED.packs={}

class ReviewEngine(web._Run):
    def __init__(self,run,offers=None,claim_verifier=None):
        super().__init__(run);self.secret=secrets.token_bytes(32)
        # Angebotene Huellen/Teilboxen je (page, group). Ohne Provider bleibt eine
        # Freigabe mit Region gesperrt (503) - die Huelle ist nie ein Beleg.
        self.region_offers=offers
        # Ein Vorschau-Beleg wird nur akzeptiert, wenn der Aussteller ihn hier
        # verifizieren kann (q2g setzt den Verifier; ein HTTP-Client kann ihn nicht faelschen).
        self.claim_verifier=claim_verifier
    def _sign(self,value):return hmac.new(self.secret,web._json(value),hashlib.sha256).hexdigest()
    def substructure(self, page, node_id):
        snap, _, projection = self._snapshot(page)
        by = projection.lookup
        if node_id not in by:
            problem(404, 'Structural node not found')
        current = {n['id']: n for n in snap['nodes']}
        return [dict(n, text=current[n['id']]['text']) for n in substructure(by[node_id], by)]

    def view(self,page):
        snap, _, projection = self._snapshot(page)
        return self._view(page, snap, projection)

    def knowledge_snapshot(self, page):
        """Read one journal prefix for the review view and Knowledge graph."""
        snap, _, projection = self._snapshot(page)
        projection.validate_hierarchy(snap['structure']['nodes'])
        return self._view(page, snap, projection), snap, projection.control

    def _view(self,page,snap,projection):
        control=projection.control; raw=control.get('nodes',[])
        by={n['id']:n for n in raw}; visited=set(); groups=[]
        # Der Kontrollbestand nach dem Replay ist die Wahrheit der Struktur. Er
        # enthaelt auch Knoeten, die Ereignisse angelegt haben (Zeilen, Zellen,
        # Regionen) und die im Basis-Snapshot noch nicht stehen; nur wirklich
        # textlose Knoeten bleiben ein Bestandsfehler.
        current={n['id']:n for n in snap['nodes']
                 if isinstance(n,dict) and isinstance(n.get('id'),str)}
        current.update({n['id']:n for n in raw
                        if isinstance(n,dict) and isinstance(n.get('id'),str)
                        and isinstance(n.get('text'),str)})
        warnings=[]
        if len(by)!=len(raw):raise web._Integrity('Duplicate structural node identifiers')
        for node in raw:
            if node['id'] in visited:
                # Bereits als Mitglied einer Elterngruppe erfasst (Zeile/Zelle/
                # Formel): kein Duplikat, sondern dieselbe Einheit.
                continue
            if node['id'] not in current:
                # Ein Strukturknoten ohne Textbeleg ist ein Bestandsfehler (500);
                # er darf nicht still aus der Seite verschwinden.
                raise web._Integrity('Strukturknoten %r ist nicht projizierbar'
                                     % (node['id'],))
            # Mitglieder aus DERSELBEN Ableitung wie der Altjournal-Zustand im
            # Replay (`page_review.unit_members`); keine Gruppierung nach Naehe,
            # Zeilenbereichen oder geratenen Formelspannen.
            members,structural,warning=unit_members(node,by,node['id'] in projection.generation)
            invalid=warning==AMBIGUOUS
            if warning and not invalid:
                warnings.append(dict(id=node['id'],reason=warning))
            ids=[n['id'] for n in members]
            if any(k not in current or k in visited for k in ids):problem(409,'Invalid group partition')
            visited.update(ids); states=[current[k] for k in ids]
            conflict=invalid
            if structural and len(ids)>1:
                try:
                    expected=parse_group(node,current[node['id']]['text'],by)
                    conflict=any(current[k]['text']!=v for k,v in expected.items())
                except ValueError:conflict=True
            groups.append(dict(id=node['id'],kind=node['kind'],role=node.get('role'),members=ids,structural=structural,
                relationship='reciprocal_parent_children' if len(ids)>1 else 'singleton',conflict=conflict))
        history=snap['history']; revision=len(history)
        # Der control-Digest ist fuer alle Gruppen derselben Seite identisch; einmal
        # statt je Gruppe serialisieren (war der groesste CPU-Posten der Ansicht).
        control_digest=digest(control)
        for group in groups:
            ids=group['members']; gnodes=[current[k] for k in ids]
            # Der Zustand kommt aus dem Journal des letzten Gruppenereignisses.
            # Gruppen ohne Zustandsfelder (Altbestand) nutzen genau die Ableitung,
            # die auch das Replay liest (`_Projection.legacy_state`) - nie die
            # Knotenflags: sonst schriebe der Schreiber einen anderen
            # `previous_state`, als der Leser replayt, und jede Fortschreibung
            # des Altbestands braeche mit einem Integritaetsfehler.
            journaled, has_state = projection.state_of(group['id'])
            state = journaled if has_state else projection.legacy_state(group['id'])
            source=dict(status='missing',bbox=None,evidence='No asserted region; absence of hints is not evidence.')
            legacy_assignment=False
            hint_states={}
            for index, event in projection.group_events.get(group['id'], ()):
                if not snap['reviewable']:continue
                action=event['operation']
                if action in ('map','map_approve'):
                    raw_bbox=event['bbox'];box=raw_bbox;evidence=None
                    # Compatibility view only: never rewrite a human journal entry.
                    if type(raw_bbox) is list and any(type(x) is float for x in raw_bbox):
                        try:
                            box=enclosing_box(raw_bbox,*snap['size_px'])
                            evidence=json.dumps({'method':'pixel_enclosure_floor_ceil_v1','original_bbox':raw_bbox,'canonical_event_sha256':digest(event)},sort_keys=True,separators=(',',':'))
                        except (TypeError,ValueError):pass  # downstream integrity validation rejects it
                    source=dict(status='manual_region',bbox=box,actor=event['actor'],reason=event['reason'],at=event['at'],image_sha256=event['image_sha256'],scope='entire group; not individual cell evidence')
                    # Provenienz nur ausweisen, wenn der Datensatz sie traegt:
                    # aeltere Freigaben bleiben unveraendert lesbar.
                    if event.get('region_origin'):source['region_origin']=event['region_origin']
                    # Belegstatus gehoert in die Quelle: nur ein `preview_claim`
                    # (oder ein daraus geerbter Beleg) belegt die Region. Eine
                    # unbelegte Zeichnung ist ein Vorschlag, kein Nachweis.
                    if event.get('attestation'):source['attestation']=event['attestation']
                    if 'region_attested' in event:source['region_attested']=event['region_attested'] is True
                    # Altbestand bleibt lesbar, wird aber nicht als menschlich
                    # bestaetigte Zuordnung ausgegeben (nicht umschreiben). Die
                    # Kennzeichnung steht ausserhalb des Nachweis-Digests.
                    if event.get('operation')=='map' and event.get('human_confirmed') is True and not event.get('schema'):
                        legacy_assignment=True
                    if evidence:source['evidence']=evidence
                if action=='unmap':source=dict(status='missing',bbox=None,evidence='Mapping withdrawn')
                # Widerruf beendet die Freigabe; Grund und Ursache bleiben lesbar.
                if action=='revoke' and event.get('cause'):source=dict(source,revoked_cause=event['cause'])
                if action=='hint':hint_states[event['hint_id']]=dict(state=event['hint_state'],reason=event['reason'],actor=event['actor'],at=event['at'])
            # Die Alt-Ereigniskette (map -> proposed, correct -> confirmed, ...) steckt
            # bereits in `legacy_state`; sie wird hier nicht ein zweites Mal angewendet,
            # damit es genau eine Ableitung gibt.
            group.update(state='conflict' if group['conflict'] else state,legacy=not has_state,source=source,hint_states=hint_states,
                         revision=revision,renderable=all(n['text'].strip() or n['kind'] in ('page','table_row','list') or (n['kind']=='table_cell' and group['kind']=='table' and group['structural'] and not group['conflict']) for n in gnodes))
            # `role` is display/diagnostic metadata added in H3.2.1; it must not change
            # persisted snapshot digests of existing knowledge stores.
            group['snapshot']=digest(dict(group={k:v for k,v in group.items() if k not in ('role','legacy')},nodes=gnodes,image=snap['image_sha256'],draft=snap['draft_sha256'],control=control_digest))
            if legacy_assignment:
                group['source']['legacy_assignment']=True
                group['legacy_assignment']=True
            issued=int(time.time()); claim=[page,group['id'],revision,group['snapshot'],issued]
            group['receipt']=dict(issued=issued,signature=self._sign(claim))
        # OCR-Blockgeometrie nur fuer die Anzeige (Orientierung beim Aufziehen der Region).
        # Die Nachweis-Digests oben bleiben unberuehrt: sie beziehen sich auf `gnodes`.
        # Eine Block-zu-Notiz-Zuordnung wird bewusst NICHT behauptet - genau sie ist Gegenstand
        # der Pruefung; die Bloecke dienen nur als sichtbare Lineatur.
        blocks=[dict(id=item.get('block_id'),kind=item.get('kind'),bbox=item['bbox'])
                for item in (control.get('geometry') or [])
                if isinstance(item,dict) and isinstance(item.get('bbox'),list) and len(item['bbox'])==4]
        # Add editor addresses after the receipt digest, without changing legacy snapshots.
        for group in groups:
            root = by[group['id']]
            if group['structural'] and not group['conflict'] and root['kind'] != 'table':
                parts = [dict(id=k, text=current[k]['text']) for k in group['members'][1:]
                         if by[k]['kind'] == 'inline_math' and by[k]['parent_id'] == root['id']]
                if parts:
                    group['editable_formulas'] = parts
        return dict(schema=VERSION,page=page,revision=revision,reviewable=snap['reviewable'],image_url=snap['image_url'],
                    image_sha256=snap['image_sha256'],size_px=snap['size_px'],groups=groups,nodes=snap['nodes'],
                    blocks=blocks if blocks else None,
                    structure=snap['structure'],
                    hints=[dict(id=digest([i,h]),hint=h) for i,h in enumerate(snap['hints'])],warnings=warnings,
                    human_review_disclaimer='Receipt proves delivery, not display. Client must attest every displayed member and source image.')
    def decide(self,page,data):
        # A legacy single-node correction must not split a coherent group.
        if data.get('action') in ('correct','approve'):
            v=self.view(page)
            if any(data.get('node_id') in g['members'] and len(g['members'])>1 for g in v['groups']):problem(409,'Use the complete group review endpoint')
        return super().decide(page,data)
    def act(self,page,data,route=None):
        # Ein Gate fuer alle Schreibrouten: zuerst die Route (Default Deny, 422),
        # dann Zustand und Attestierung. Die Route kommt vom Aufrufer, nicht aus
        # dem Body - q2f uebergibt /api/page-edit, q2g /api/q2g/confirm.
        check_route(route or '/api/pages/*/engine', data.get('action') if type(data) is dict else None)
        snap, _, projection = self._snapshot(page)
        view = self._view(page,snap,projection)
        base = projection.control_sha
        event = (self._prepare_corrections(page, data, snap, projection, view)
                 if data.get('action') == CORRECT_UNITS else self._prepare(page,data,snap,projection,view))
        return self._publish(page,snap,base,event)

    def _prepare_corrections(self, page, data, snap, projection, view):
        items, actor = data.get('items'), data.get('actor')
        if (set(data) != {'action', 'actor', 'human_confirmed', 'items'}
                or data['human_confirmed'] is not True or type(actor) is not str
                or not 1 <= len(actor.strip()) <= 128 or type(items) is not list or not 1 <= len(items) <= 6):
            problem(400, 'Explicit human confirmation and one to six correction items required')
        fields = {'group_id', 'revision', 'snapshot', 'receipt', 'displayed', 'text'}
        event = self._bound_event(page, snap, projection, actor, CORRECTION_ENGINE, CORRECT_UNITS)
        event['items'] = []
        blocked = {w['id'] for w in view['warnings']}
        for item in items:
            if type(item) is not dict or set(item) not in (fields, fields | {'member_id'}):
                problem(400, 'Invalid correction item')
            group = self._review_claim(page, dict(item, actor=actor, human_confirmed=True), view)
            if group['id'] in blocked:
                problem(422, 'Correction group has ambiguous structure')
            check_transition(group, 'correct_units')
            # Eine Korrektur kann mehrere Gruppen treffen; jede Gruppe bekommt ihre
            # eigene Zustandsstufe. Treffen die Gruppen unterschiedliche Zustaende,
            # gilt `state_scope='per_item'`. Der Zielzustand kommt aus der einen
            # Uebergangstabelle (`confirmed`: menschlich bestaetigt, nicht freigegeben).
            chain = expected_transitions('correct_units', group['state'])
            event['items'].append({k: item[k] for k in item.keys() & {'group_id', 'displayed', 'text', 'member_id'}}
                                  | {'previous_state': group['state'], 'state_after': chain[-1],
                                     'transitions': chain})
        states = {item['previous_state'] for item in event['items']}
        uniform = len(states) == 1
        replaced = sorted(states & {'approved', 'partial'})
        # Bei gemischten Vorbedingungen traegt das Ereignis selbst KEINEN
        # Zustandswechsel: `state_scope='per_item'`, leere Kette, `state_after`
        # gleich dem Platzhalter `previous_state`. Die Stufen stehen je Item.
        previous = next(iter(states)) if uniform else event['items'][0]['previous_state']
        chain = expected_transitions('correct_units', previous) if uniform else []
        event = journal_fields(
            event, previous=previous, chain=chain,
            cause={'kind': 'human_correction', 'actor': actor,
                   'groups': [item['group_id'] for item in event['items']],
                   **({'revoked_cause': 'replaced', 'replaced': replaced} if replaced else {})},
            transition='corrected')
        event['state_scope'] = 'event' if uniform else 'per_item'
        try:
            apply_corrections(projection, view['revision'], event)
        except (ValueError, RecursionError) as exc:
            problem(422, str(exc))
        return event

    def batch(self,page,actor,confirmed,units,*,region_offers):
        """Persoenliche Batch-Freigabe. `region_offers(page, group)` liefert die vom
        Quellenvergleich angebotenen Huellen/Teilboxen; eine Koinzidenz ist kein
        Freigabebeleg. Ohne diesen Waechter ist der Pfad nicht aufrufbar (fail-closed).

        Je Einheit gilt: entweder ein signierter Vorschau-Beleg (`claim`), oder die
        Einheit ist bereits `confirmed` und die Box ist die dort gebuchte Region
        (kein neuer Regionsanspruch). Alles andere ist 422 - der Sammelweg ist kein
        Ersatz fuer den fehlenden Beleg.
        """
        if confirmed is not True or type(actor) is not str or not 1<=len(actor.strip())<=128:
            problem(400,'Persönliche Bestätigung und Name erforderlich')
        if type(units) is not list or not 1<=len(units)<=12:
            problem(400,'Eine bis zwölf persönlich geprüfte Einheiten auswählen')
        if not callable(region_offers):
            problem(500,'Batch-Freigabe ohne Prüfung der angebotenen Regionen')
        snap, _, projection = self._snapshot(page)
        view = self._view(page,snap,projection)
        groups = {g['id']:g for g in view['groups']}
        blocked = {w['id'] for w in view['warnings']}
        fields = {'group_id','revision','snapshot','receipt','displayed','bbox'}
        items, seen = [], set()
        for unit in units:
            if (type(unit) is not dict or set(unit) not in (fields, fields|{'claim'})
                    or type(unit['group_id']) is not str or unit['group_id'] in seen):
                problem(400,'Ungültige oder doppelte Einheit')
            g = groups.get(unit['group_id'])
            if not g or g['id'] in blocked or g['kind'] in ('page','list','table_row','table_cell','inline_math'):
                problem(422,'Diese Einheit kann nicht unabhängig freigegeben werden')
            seen.add(g['id'])
            claim = unit.get('claim')
            stored = bool(claim is None and g['state']=='confirmed'
                          and g['source'].get('bbox') and list(unit['bbox'])==list(g['source']['bbox']))
            if claim is None and not stored:
                problem(422,'Batch-Freigabe braucht je Einheit einen signierten Beleg; ohne Beleg '
                            'nur bereits bestätigte Einheiten mit ihrer gebuchten Region')
            payload = dict(unit, action='map_approve', actor=actor, human_confirmed=True,
                reason='Persönlich geprüfte Originalregion im Seitenreview; keine Zellfreigabe.')
            item = self._prepare(page, payload, snap, projection, view, check_image=False,
                                 offers=region_offers, stored_region=stored)
            # Ein signierter Vorschau-Beleg ist die Pruefung: die Vorschau hat die Region
            # bereits gegen die angebotene Huelle geprueft (fail-closed dort). Der geometrische
            # Waechter gilt hier nur noch fuer den beleglosen `stored`-Pfad - genau wie in
            # `act`, das bei vorhandenem Beleg ohne `offered` arbeitet.
            if claim is None:
                self._reject_offered_region(page, g, item['bbox'], region_offers,
                                            attested=item.get('region_attested') is True)
            items.append(item)
        self._check_image(page,view['size_px'])
        event = self._bound_event(page,snap,projection,actor, BATCH,'approve_units')
        event['items'] = items
        # Jedes Item traegt seine eigene Kette (pending -> confirmed -> approved,
        # revoked -> ... oder confirmed -> approved). Das Ereignis selbst nennt die
        # gemeinsame Zielstufe; liefen die Vorbedingungen auseinander, behauptet es
        # mit `state_scope='per_item'` KEINEN eigenen Zustandswechsel.
        states = {item['previous_state'] for item in items}
        chains = {tuple(item['transitions']) for item in items}
        uniform = len(states) == 1 and len(chains) == 1
        previous = items[0]['previous_state']
        event = journal_fields(
            event, previous=previous,
            chain=(list(items[0]['transitions']) if uniform else []),
            cause={'kind': 'human_approval', 'actor': actor,
                   'groups': [item['group_id'] for item in items]},
            transition=transition_of('map_approve'))
        event['state_scope'] = 'event' if uniform else 'per_item'
        try:
            for item in items: projection.replay_event(len(snap['history']), item, strict=True)
        except ValueError as exc:problem(422,str(exc))
        return self._publish(page,snap,projection.control_sha,event)

    def _offered(self,page,group_id,*,required=False,provider=None):
        """Vom Quellenvergleich angebotene Huellen/Teilboxen.

        Ein Vergleichsfehler ist nie "nichts angeboten": er bricht ab. Fuer eine
        Freigabe mit Region ist ein fehlender Vergleich 503 (fail-closed), fuer
        einen reinen Vorschlag nur ein ausgewiesener Zustand (`offered_checked=False`).
        """
        provider = provider if provider is not None else self.region_offers
        if not callable(provider):
            if required:problem(503,'Quellenvergleich nicht verfügbar: Freigabe mit Region gesperrt')
            return None
        try:
            offered = provider(page, group_id)
        except web._Problem:
            raise
        except Exception as exc:problem(503,'Angebotene Regionen nicht prüfbar: '+str(exc))
        if type(offered) not in (list,tuple):problem(503,'Angebotene Regionen nicht prüfbar: unerwartete Antwort')
        return list(offered)

    def _reject_offered_region(self,page,group,box,region_offers,*,attested=False):
        """Die Huelle ist kein Freigabebeleg: Koinzidenz mit einer angebotenen
        Geometrie bricht ab. Vergleichsfehler brechen ebenfalls ab (nie stilles [])."""
        offered = self._offered(page,group['id'],required=True,provider=region_offers)
        reject_offered(box, offered, attested=attested)

    def _region_origin(self,page,group,data,v,*,approval_required=False):
        """Herkunft der Region aus dem signierten Beleg ableiten (nie aus dem Body).

        `region_origin` im Body ist ein Eingabefehler (400): die Herkunft ist eine
        Aussage ueber die Pruefung, nicht ueber den Wunsch des Clients. Ein
        *Vorschlag* (`map`) ohne Beleg ist ausdruecklich unattestiert (`drawn`);
        eine *Freigabe* mit Region (`map_approve`) braucht einen geprueften Beleg
        und ist ohne ihn 422.
        """
        if 'region_origin' in data:
            problem(400,'region_origin kommt aus dem signierten Freigabebeleg, nicht aus dem Body')
        token=data.get('claim')
        if token is None:
            if approval_required:
                problem(422,'Freigabe mit Region braucht einen signierten Beleg (Vorschau); '
                            'ohne Beleg ist nur `map` als unbelegter Vorschlag moeglich')
            return None,'drawn'
        if not callable(self.claim_verifier):
            problem(422,'Beleg nicht prüfbar: kein Verifier gesetzt')
        try:
            claim=self.claim_verifier(token)
        except web._Problem:
            raise
        except Exception as exc:problem(422,'Beleg ungültig: '+str(exc))
        if type(claim) is not dict:problem(422,'Beleg ungültig')
        if (claim.get('group')!=group['id'] or claim.get('revision')!=v['revision']
                or claim.get('page')!=page):problem(409,'Beleg gehört zu einer anderen Revision oder Einheit')
        origin=origin_of_claim(claim)
        if origin is None:problem(422,'Beleg trägt keine Freigabe-Provenienz')
        check_attestation(claim,origin)
        claimed=claim.get('bbox')
        if type(claimed) is list and len(claimed)==4 and list(data['bbox'])!=list(claimed):
            problem(409,'Region widerspricht dem Beleg')
        return claim,origin

    def _bound_event(self,page,snap,projection,actor,version,operation):
        return dict(engine=version,operation=operation,action='engine',page=page,
                    previous_revision=len(snap['history']),review_sha256=snap['structure']['review_sha256'],
                    draft_sha256=snap['draft_sha256'],image_sha256=snap['image_sha256'],
                    control_sha256=projection.control_sha,actor=actor,human_confirmed=True,
                    at=datetime.now(timezone.utc).isoformat())

    def _check_image(self,page,size):
        from PIL import Image
        try:
            checked(self.path)
            with Image.open(self.path/page/'source/page.png') as bound_image:
                if list(bound_image.size)!=size:raise ValueError('Bildgröße widerspricht gebundener Seite')
        except (ValueError,OSError) as exc:problem(409,'Knowledge-Integritätsprüfung fehlgeschlagen: '+str(exc))

    def _review_claim(self,page,data,v):
        # Fehlende Parameter sind Eingabefehler (400), keine Serverfehler.
        if (type(data.get('actor')) is not str or not 1<=len(data['actor'].strip())<=128
                or data.get('human_confirmed') is not True or type(data.get('revision')) is not int):
            problem(400,'Explicit human actor/confirmation required')
        if type(data.get('group_id')) is not str or type(data.get('snapshot')) is not str:problem(400,'Invalid group reference')
        group=next((g for g in v['groups'] if g['id']==data['group_id']),None)
        if not v['reviewable'] or not group or data['revision']!=v['revision'] or data['snapshot']!=group['snapshot']:problem(409,'Stale or unreviewable snapshot; reload')
        receipt=data.get('receipt')
        if type(receipt) is not dict or set(receipt)!={'issued','signature'} or type(receipt['issued']) is not int or type(receipt['signature']) is not str:problem(400,'Invalid display receipt')
        issued=receipt['issued'];claim=[page,group['id'],v['revision'],group['snapshot'],issued]
        if not 0<=time.time()-issued<=1800 or not hmac.compare_digest(receipt['signature'],self._sign(claim)):problem(409,'Expired or invalid receipt')
        if data.get('displayed')!=group['members']:problem(400,'Every group member must be explicitly displayed, in order')
        return group

    def _prepare(self,page,data,snap,projection,v,*,check_image=True,offers=None,stored_region=False):
        common={'action','group_id','revision','snapshot','receipt','displayed','actor','human_confirmed'}
        extras={'approve':{'ack_missing_source'},'confirm':set(),'correct':{'text'},'revoke':set(),'defer':{'reason'},'reopen':set(),
                'map':{'bbox','reason'},'map_approve':{'bbox','reason'},'unmap':{'reason'},'hint':{'hint_id','hint_state','reason'},
                INSERT:{'position','cells'},'add_unit':{'text'},'remove_unit':set(),
                'classify_unit':{'role','level','target','text'}}
        action=data.get('action')
        if type(action) is not str or action not in extras:problem(400,'Unknown fields or action')
        if 'region_origin' in data:
            problem(400,'region_origin kommt aus dem signierten Freigabebeleg, nicht aus dem Body')
        # `parent` is an optional additive field; old clients and old journals omit it.
        allowed=[common|extras[action]]
        if action=='classify_unit':allowed.append(common|extras[action]|{'parent'})
        # An adopted reconstruction may carry the checked region it was derived from.
        if action=='correct':allowed.append(common|extras[action]|{'bbox'})
        # `region_origin` ist die Provenienz der Region und kommt aus dem Beleg -
        # nicht aus dem Body. Der Body darf nur `bbox`/`reason`/`claim` liefern.
        if action in ('map','map_approve'):allowed.append(common|extras[action]|{'claim'})
        # Ein Widerrufsgrund ist erlaubt, aber optional (aeltere Clients senden ihn nicht).
        if action=='revoke':allowed.append(common|extras[action]|{'reason'})
        # Teilmengen-Pruefung: optionale Felder (z.B. `claim`) duerfen fehlen,
        # aber kein unbekanntes Feld darf mitgeschickt werden.
        if not any(set(data) <= option for option in allowed):problem(400,'Unknown fields or action')
        group=self._review_claim(page,data,v)
        if type(data.get('human_confirmed')) is not bool:problem(400,'human_confirmed must be boolean')
        if data['human_confirmed'] is not True:problem(400,'Nur bestätigte menschliche Aktionen werden journalisiert')
        if action in ('defer','map','map_approve','unmap','hint') and (type(data.get('reason')) is not str or not 1<=len(data['reason'].strip())<=2000):problem(400,'Reason required')
        if action in ('add_unit','remove_unit','classify_unit'):
            try:
                spec = {} if action=='remove_unit' else (
                    dict(text=data['text'],ids=['s'+secrets.token_hex(16) for _ in parse_unit(data['text'])]) if action=='add_unit'
                    else {k:data[k] for k in ('role','level','target','text')} | ({'parent':data['parent']} if 'parent' in data else {}))
                chain=check_transition(group,action)
                event = dict(self._bound_event(page,snap,projection,data['actor'],EDIT,action),group_id=group['id'],unit=spec,
                             schema=EVENT_SCHEMA,previous_state=group['state'],
                             state_after=chain[-1] if chain else group['state'],transitions=chain,
                             cause=dict(kind='human_structure_edit',actor=data['actor'],change=action))
                projection.page_edit(event,v['revision'])
            except ValueError as exc:problem(422,str(exc))
            return event
        if action == INSERT:
            if group['kind'] != 'table' or not group['structural'] or group['conflict'] or not group['renderable']:
                problem(422, 'Insertion requires a coherent table group')
            cells = data['cells']
            if type(cells) is not list or not 1 <= len(cells) <= 100:
                problem(422, 'Invalid cell list')
            event = dict(engine=STRUCTURE_ENGINE, action='engine', operation=INSERT, page=page,
                         group_id=group['id'], previous_revision=v['revision'], review_sha256=digest(snap['history']),
                         control_sha256=projection.control_sha, draft_sha256=snap['draft_sha256'],
                         image_sha256=snap['image_sha256'], displayed=group['members'], actor=data['actor'],
                         human_confirmed=True, at=datetime.now(timezone.utc).isoformat(),
                         position=data['position'], cells=list(cells), row_id='s'+secrets.token_hex(16),
                         cell_ids=['s'+secrets.token_hex(16) for _ in cells],
                         schema=EVENT_SCHEMA,previous_state=group['state'],state_after='pending',
                         transitions=['pending'],
                         cause=dict(kind='human_structure_edit',actor=data['actor'],change=INSERT))
            try:
                projection.insert(event, v['revision'])
            except (ValueError, RecursionError) as exc:
                problem(422, str(exc))
            return event
        by={n['id']:n for n in snap['nodes']};raw=projection.control;rby=projection.lookup
        event=dict(engine=VERSION,operation=action,group_id=group['id'],node_id='@group:'+group['id'],action='engine',
                   actor=data['actor'],human_confirmed=True,at=datetime.now(timezone.utc).isoformat(),
                   draft_sha256=snap['draft_sha256'],image_sha256=snap['image_sha256'],control_sha256=digest(raw),
                   snapshot=group['snapshot'],displayed=group['members'],receipt=data['receipt'],previous_state=group['state'],decisions=[])
        if action in ('approve', 'map_approve'):
            event.update(page=page,previous_revision=v['revision'], review_sha256=snap['structure']['review_sha256'])
        chain=None
        if action=='approve':
            if type(data['ack_missing_source']) is not bool:problem(400,'ack_missing_source must be boolean')
            if group['conflict'] or not group['renderable']:problem(409,'Group has conflicting or nonrenderable content')
            missing=group['source']['status']=='missing'
            # Freigabe ohne Region ist eine Textfreigabe: sie behauptet keine
            # Region und damit auch keinen Regionsbeleg (`attested=False`).
            # Aus `pending` gibt es genau einen ehrlichen Schritt - nur fuer die
            # ausdruecklich quittierte fehlende Quelle; sonst ist erst zu
            # bestaetigen (409). Das Ereignis traegt diesen Grund selbst.
            if group['state']=='pending' and not (missing and data['ack_missing_source']):
                problem(409,'Freigabe aus pending nur bei quittierter fehlender Quelle; '
                            'sonst erst Region zuordnen und bestätigen')
            chain=check_confirmation(group,'approve',attested=False,
                acknowledged=data['ack_missing_source'],
                require_ack=missing)
            if group['state']=='pending':
                event['cause']=dict(kind='approval_without_source',actor=data['actor'],
                                    acknowledged='missing_source')
            event['ack_missing_source']=data['ack_missing_source']
            event['attestation']='display_receipt'
            event['region_attested']=False
        if action=='revoke':
            chain=check_transition(group,'revoke')
            # Pflichtgrund: ein Widerruf ohne Begruendung ist im Journal nicht
            # nachvollziehbar und wird nicht geschrieben (400).
            reason=check_reason('revoke',data.get('reason'))
            event['reason']=reason
            event['cause']=dict(kind='human_revoke',actor=data['actor'],reason=reason)
        if action=='reopen':
            chain=check_transition(group,'reopen')
        if action=='correct':
            chain=check_transition(group,'correct')
            if not group['structural'] and rby[group['id']].get('children'):problem(422,'Unsupported structural root cannot be edited independently')
            if type(data['text']) is not str or not data['text'].strip() or len(data['text'])>100000:problem(400,'Invalid corrected text')
            if data['text']==by[group['id']]['text'] and not group['conflict']:problem(409,'No change')
            if group['state'] in ('approved','partial'):
                # Eine bestehende Freigabe wird nicht still ersetzt: das Ereignis
                # traegt den Widerruf selbst (`revoked` -> `confirmed`) und nennt
                # als Grund `replaced`.
                event['cause']=dict(kind='human_correction',actor=data['actor'],change='correct',
                                    revoked_cause='replaced',replaced=group['state'])
            # Adoption of a reconstructed structure must address exactly the stored,
            # image-bound region; a preview or a stale box cannot be smuggled in.
            if 'bbox' in data:
                source_box=group['source'].get('bbox')
                if (type(data['bbox']) is not list or len(data['bbox'])!=4
                        or not all(type(v) in (int,float) and math.isfinite(v) for v in data['bbox'])):
                    problem(400,'Ungültige Regionsbindung')
                if not source_box or list(data['bbox'])!=list(source_box):problem(409,'Korrektur ist nicht an die geprüfte Originalregion gebunden')
                event['bbox']=list(source_box)
            try:
                changes=parse_group(rby[group['id']],data['text'],rby) if group['structural'] or len(group['members'])>1 or not rby[group['id']].get('children') else {group['id']:data['text']}
            except ValueError as exc:problem(422,str(exc))
        else:changes={}
        if action in ('map','map_approve'):
            box=data['bbox'];size=v['size_px']
            if not size or not bbox_ok(box,*size):problem(400,'Region muss ganzzahliges Bildpixel-xyxy innerhalb der gebundenen Seite sein')
            # Herkunft kommt aus dem signierten Beleg, NIE aus dem Request-Body.
            # `map_approve` ist die Freigabe MIT Region und ohne Beleg 422; `map`
            # schreibt hoechstens einen unbelegten Vorschlag (`drawn`).
            claim,origin=self._region_origin(
                page,group,data,v,approval_required=action=='map_approve' and not stored_region)
            if stored_region and claim is None:
                # Nur `confirmed`: die Box ist die dort gebuchte Region, kein neuer
                # Regionsanspruch. Herkunft kommt aus der gespeicherten Quelle.
                origin=group['source'].get('region_origin') or 'drawn'
                if origin not in REGION_ORIGINS or origin=='offered':origin='drawn'
            inherited=(stored_region and claim is None and origin in ATTESTED_ORIGINS
                       and group['source'].get('attestation')=='preview_claim')
            # Ein signierter Beleg hat die Unabhaengigkeit bereits im Preview gegen
            # die Angebotsliste geprueft; das Ergebnis steckt signiert im Beleg
            # (`provenance.independent`). Der Commit darf deshalb nicht davon
            # abhaengen, dass der Quellenvergleich JETZT noch einmal rechenbar ist
            # (sonst scheitert eine bereits dauerhaft gebuchte Bestaetigung mit 503).
            # Unbelegte Clientboxen bleiben fail-closed: ohne Beleg ist die
            # Angebotsliste fuer Vorschlag und Freigabe Pflicht (503 ohne Provider).
            offered=None if claim is not None else self._offered(
                page,group['id'],required=True,provider=offers)
            attested=claim is not None or inherited
            chain=check_confirmation(group,action,bbox=box,origin=origin,claim=claim,offered=offered,
                                     region=True,attested=attested)
            event['region_origin']=origin
            event['region_attested']=attested
            event['offered_checked']=claim is not None or offered is not None
            event['attestation']=('preview_claim' if claim is not None else
                                  'inherited_claim' if inherited else
                                  'unattested_region' if stored_region else 'unattested_proposal')
            if action=='map_approve' and check_image:self._check_image(page,size)
            event['bbox']=box
        if action=='hint':
            if data['hint_id'] not in [h['id'] for h in v['hints']] or data['hint_state'] not in ('open','acknowledged','dismissed','resolved'):problem(400,'Unknown hint or state')
            event.update(hint_id=data['hint_id'],hint_state=data['hint_state'],reason=data['reason'])
        elif action in ('map','map_approve','unmap','defer'):event['reason']=data['reason']
        if action!='hint':
            # Das Journal-Schema verlangt je Mitglied einen Eintrag in der Aktionsart
            # der Operation. Reine Vorschlags- und Ordnungsschritte (map, unmap,
            # defer, reopen) behaupten deshalb ausdruecklich keine menschliche
            # Entscheidung: human_confirmed bleibt False, `cause` nennt den
            # Zustandswechsel. Widerruf und Korrektur bleiben menschlich bestaetigt.
            derived=action in DERIVED_OPERATIONS
            for key in group['members']:
                n=by[key]
                decision=dict(node_id=key,action=DECISION_NAMES[action],
                    text=changes.get(key,n['text']),previous_text=n['text'],node_sha256=n['node_sha256'],draft_sha256=snap['draft_sha256'],
                    image_sha256=snap['image_sha256'],actor=data['actor'],at=event['at'],group_id=group['id'],human_confirmed=not derived)
                if derived:decision['cause']=dict(kind='state_change',operation=action)
                event['decisions'].append(decision)
        if chain is None:chain=check_transition(group,action)
        # Journal als Zustandsautoritaet: `previous_state`/`state_after`/`transitions`
        # stehen in JEDEM Gruppenereignis; der Reader prueft die Kette.
        return journal_fields(
            event, previous=group['state'], chain=chain,
            cause=event.get('cause') or dict(kind=CAUSES.get(action,'human_'+action),actor=data['actor']),
            transition=transition_of(action))

    def _publish(self, page, snap, control_sha, event):
        if len(web._json(event)) > web._MAX_REQUEST:
            problem(413, 'Transaction too large to replay safely')
        # Recheck the exact evidence and journal prefix; immutable publish is the page-wide CAS.
        check, _, projection = self._snapshot(page)
        if (check['history'] != snap['history'] or check['draft_sha256'] != snap['draft_sha256']
                or check['image_sha256'] != snap['image_sha256'] or projection.control_sha != control_sha
                or not check['reviewable']):
            problem(409, 'Evidence changed')
        # Gate: der Kandidat wird in einem eigenen Snapshot genau so replayt, wie der
        # Reader ihn spaeter liest (`apply_candidate`). Ein Fehler bricht vor dem
        # Schreiben ab (422); der Snapshot selbst wird nicht veroeffentlicht.
        self._snapshot(page, candidate=web._decode(web._json(event)), base_history=snap['history'])
        revision = len(snap['history'])
        web._append(self.path, page, revision, event)
        return dict(schema=event['engine'], page=page, revision=revision+1, event=event)

    def statistics(self):
        vs=[self.view(p) for p in self.pages()];groups=[g for v in vs for g in v['groups']];nodes=[n for v in vs for n in v['nodes']]
        return dict(technical_nodes=dict(total=len(nodes),approved=sum(n['approved'] for n in nodes)),
                    scientific_units=dict(total=len(groups),states=dict(Counter(g['state'] for g in groups)),definition='structurally proven groups plus singletons; not an assertion of scientific completeness'),
                    pages=dict(total=len(vs),fully_approved=sum(bool(v['groups']) and all(g['state']=='approved' for g in v['groups']) for v in vs)),
                    missing_source_groups=sum(g['source']['status']=='missing' for g in groups),conflicts=sum(g['conflict'] for g in groups))
