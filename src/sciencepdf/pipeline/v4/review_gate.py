"""Ein serverseitiges Gate fuer alle schreibenden Pfade.

Jeder schreibende Pfad fragt hier: /api/page-edit, /api/page-batch, die
Editor-Routen (/api/editor/correct, /api/editor/insert-row, /api/editor/region),
/api/pages/<p>/review, /api/pages/<p>/engine, /api/q2g/confirm und der CAS-Publish
in web._append. Keine Route und keine UI entscheidet selbst.

Die Vorschau (/api/q2g/preview) ist bewusst KEINE Schreibroute: sie prueft den
Vergleich, verweigert Koinzidenzen und gibt nur signierte Belege (Token) aus. Sie
steht deshalb nicht in `ROUTE_ACTIONS`; das Default Deny gilt fuer sie wie fuer
jede unbekannte Route (422). Geschrieben wird erst mit dem Beleg auf
/api/q2g/confirm.

Zustandsautoritaet ist das Journal, nicht die Anzeige: `web._Projection` rekonstruiert
den Zustand jeder Gruppe aus `state_after` des letzten Gruppenereignisses und prueft
die Kette (`previous_state` == vorheriger `state_after`). Die Tabelle hier ist die
*Vorbedingung* dazu: sie sagt, welche Aktion aus welchem Zustand ueberhaupt schreiben
darf. Unbekannte Aktion oder unbekannte Route = 422 (Default Deny, fail-closed).

Zustaende: `pending`, `proposed`, `confirmed`, `approved`, `partial`, `deferred`,
`conflict`, `revoked`. `partial` und `conflict` sind reine Lese-Zustaende (Altbestand
bzw. Strukturbefund); neue Schreiber erzeugen sie nicht.

Vier Regeln, die nicht vermischt werden duerfen:

* Die Koinzidenzpruefung (jede Kante <= 2 px oder IoU >= 0.97) ist ein
  **Ablehnungsfilter**. Sie kann eine Region nur verwerfen, niemals belegen.
* Fuer eine *unbelegte* Clientbox ist der Filter strenger: eine Verschiebung um
  wenige Pixel (> IoU 0.97, aber < 4 px je Kante) und jede Containment-Beziehung
  (Box in Huelle oder Huelle in Box) gilt ebenfalls als angebotene Geometrie. Eine
  echte Zeichnung belegt nur ein signierter Beleg (`drawn_attested`).
* Unabhaengigkeit folgt aus dokumentierter Provenienz: `region_origin` benennt,
  ob die Region belegt gezeichnet (`drawn_attested`), unbelegt gezeichnet (`drawn`)
  oder eine gebundene angebotene Geometrie (`candidate`) war. Eine `reference`-
  Provenienz gibt es nicht: die Vorschau stellt nur Belege fuer Zeichnungen
  (`manual`) und gebundene Kandidaten (`candidate`) aus.
* `region_origin` kommt aus dem signierten Beleg, niemals aus dem Request-Body:
  der Body darf die Herkunft nicht nennen (400). Wer eine *Region* als Freigabe
  bucht (`map_approve`), braucht einen geprueften Beleg (422 ohne Beleg);
  `map` schreibt nur einen unbelegten Vorschlag (`drawn`).
"""
from . import web


def problem(code, message):
    raise web._Problem(code, message)


REGION_EDGE_TOLERANCE_PX = 2
REGION_IOU_MIN = 0.97
# Kantenabstand, ab dem eine unbelegte Box als verschobene Kopie der angebotenen
# Huelle gilt. Die Grenze ist bewusst groesser als die Koinzidenztoleranz: eine
# 3-px-Verschiebung ist keine unabhaengige Zeichnung, nur weil IoU unter 0.97 faellt.
REGION_NEAR_TOLERANCE_PX = 4
# `offered` ist als Herkunft benennbar, aber keine Grundlage einer Freigabe.
REGION_ORIGINS = ('drawn_attested', 'drawn', 'candidate', 'offered')
# Herkuenfte, die Unabhaengigkeit von der angebotenen Geometrie belegen koennen.
INDEPENDENT_ORIGINS = ('drawn_attested', 'drawn')
# Herkuenfte, die ueber gebundene Anker (Text/Tabelle) belegt sind.
BOUND_ORIGINS = ('candidate',)
# Welcher Vorschau-Vorschlag zu welcher Herkunft fuehrt (unbelegt). Nur diese
# beiden Provenienzen stellt die Vorschau aus; eine dritte gibt es nicht.
ORIGIN_BY_PROPOSAL = {'manual': 'drawn', 'candidate': 'candidate'}
# Welche Herkunft ein *gepruefter* Beleg derselben Provenienz traegt.
ATTESTED_ORIGIN = {'drawn': 'drawn_attested', 'candidate': 'candidate'}
# Herkuenfte, die eine *regionale Freigabe* tragen koennen. Sie entstehen nur aus einem
# serverseitig geprueften Vorschau-Beleg (`origin_of_claim`), nie aus einer gezeichneten
# Clientbox und nie aus einem gespeicherten `confirmed`-Zustand. Der Zweischritt
# map (unbelegt) -> confirm -> map_approve ist damit keine Freigabe mehr.
ATTESTED_ORIGINS = ('drawn_attested', 'candidate')

# --- Geschlossene Zustandsuebergangstabelle --------------------------------
STATES = ('pending', 'proposed', 'confirmed', 'approved', 'partial', 'deferred', 'conflict', 'revoked')
# `from` = erlaubte Vorbedingungen im Zwei-Schritt-Weg; `atomic_from` = Vorbedingungen,
# aus denen ein *belegtes* Ereignis den Zwischenschritt `confirmed` mitnimmt
# (`transitions: ['confirmed', 'approved']`). `direct_from` = Vorbedingungen, aus
# denen ein Ereignis ohne Zwischenschritt direkt in `to` geht (nur mit ausdruecklicher
# Begruendung im Ereignis; siehe check_state_fields). `revoke_from` = Vorbedingungen,
# deren bestehende Freigabe zuerst widerrufen wird (`transitions: ['revoked', to]`).
# `to=None` heisst: kein Zustandswechsel.
TRANSITIONS = {
    'map': {'from': ('pending', 'proposed', 'confirmed', 'deferred', 'revoked'), 'to': 'proposed'},
    'confirm': {'from': ('proposed',), 'to': 'confirmed'},
    # Freigabe ohne Region: `confirmed` ist der regulaere Weg. Aus `pending` gibt
    # es genau EINEN ehrlichen Schritt (`direct_from`): fehlende Quelle, vom
    # Menschen ausdruecklich quittiert (`ack_missing_source`). Das Ereignis
    # journalisiert dann `transitions: ['approved']` - kein synthetisches
    # `confirmed`, das nie stattgefunden hat. `revoked`/`deferred` werden nicht
    # mehr atomar mitgenommen: dorthin fuehrt nur der Weg ueber `map`/`confirm`,
    # oder es wird zuerst `reopen`/`map` verlangt (409).
    'approve': {'from': ('confirmed',), 'to': 'approved', 'direct_from': ('pending',)},
    # Regionale Freigabe: nur mit geprueftem Vorschau-Beleg (claim). Der Beleg
    # rechtfertigt den Zwischenschritt `confirmed`; ohne Beleg ist der Pfad 422.
    'map_approve': {'from': ('confirmed',), 'to': 'approved',
                    'atomic_from': ('pending', 'revoked', 'deferred')},
    'revoke': {'from': ('confirmed', 'approved', 'partial'), 'to': 'revoked', 'reason': True},
    # `defer` ist ein Aufschub unbestaetigter Arbeit. Eine bestehende Freigabe
    # (`approved`/`partial`) wird nicht aufgeschoben, sondern widerrufen (409).
    'defer': {'from': ('pending', 'proposed', 'confirmed', 'revoked'),
              'to': 'deferred', 'reason': True},
    'unmap': {'from': ('proposed', 'confirmed'), 'to': 'pending', 'reason': True},
    'reopen': {'from': ('deferred',), 'to': 'pending'},
    'hint': {'from': STATES, 'to': None},
    # `correct`/`correct_units` ersetzen die Einheit nach menschlicher Korrektur.
    # Ergebnis ist `confirmed`, nicht `pending`: der Mensch hat den Text bestaetigt
    # (Ereignisname bleibt `corrected`, `human_confirmed` bleibt True). Eine
    # bestehende Freigabe faellt dabei NICHT still: aus `approved`/`partial` wird
    # zuerst `revoked` (cause `replaced`) journalisiert, dann `confirmed`.
    'correct': {'from': ('pending', 'proposed', 'confirmed', 'deferred',
                         'revoked', 'conflict'), 'to': 'confirmed',
                'revoke_from': ('approved', 'partial')},
    'correct_units': {'from': ('pending', 'proposed', 'confirmed', 'deferred',
                               'revoked', 'conflict'), 'to': 'confirmed',
                      'revoke_from': ('approved', 'partial')},
    'classify_unit': {'from': STATES, 'to': 'pending'},
    'add_unit': {'from': STATES, 'to': 'pending'},
    'remove_unit': {'from': STATES, 'to': 'pending'},
    'insert_table_row': {'from': STATES, 'to': 'pending'},
    # Legacy-Einzelknoten (Seiten ohne Gruppenprotokoll). Eigene, benannte Aktionen:
    # sie koennen keine Gruppenfreigabe schreiben, weil web._Run.decide Seiten mit
    # Gruppenprotokoll als Ganzes abweist (409). Das Ereignis behauptet keine
    # menschliche Bestaetigung (human_confirmed=False) und heisst `legacy-node-decision`.
    'approve_node': {'from': ('pending', 'revoked'), 'to': 'approved', 'legacy': True},
    'revoke_node': {'from': ('approved',), 'to': 'revoked', 'legacy': True, 'reason': True},
    'correct_node': {'from': ('pending', 'approved', 'revoked'), 'to': 'pending', 'legacy': True},
}
# Aktionen, die eine bestehende Freigabe niemals still umschreiben duerfen.
APPROVAL_ACTIONS = ('map_approve', 'approve', 'correct_units')
# Gemeinsamer Vertrag von Schreiber und Replay (H3.2.2 Abnahme P1): abgeleitete
# Zustandsschritte behaupten keine menschliche Entscheidung (human_confirmed=False).
# Alle anderen Gruppenoperationen sind menschlich bestaetigt (human_confirmed=True).
DERIVED_OPERATIONS = ('map', 'unmap', 'defer', 'reopen')
# Journal-Schema der Gruppenereignisse. `schema` fehlt im Altbestand; der Reader
# akzeptiert beide Formen und kennzeichnet den Altbestand als `legacy`.
EVENT_SCHEMA = 'review-event-2'

# Routen und die Aktionen, die sie ueberhaupt an das Gate geben duerfen.
ROUTE_ACTIONS = {
    '/api/page-edit': ('map', 'confirm', 'correct', 'correct_units', 'approve', 'revoke', 'defer',
                       'unmap', 'reopen', 'hint', 'classify_unit', 'insert_table_row', 'add_unit',
                       'remove_unit'),
    '/api/page-batch': ('map_approve',),
    '/api/pages/*/review': ('correct_node', 'approve_node', 'revoke_node'),
    '/api/pages/*/engine': ('map', 'map_approve', 'confirm', 'correct', 'correct_units', 'approve',
                            'revoke', 'defer', 'unmap', 'reopen', 'hint', 'classify_unit',
                            'insert_table_row', 'add_unit', 'remove_unit'),
    # Editor-Routen: die Korrektur am Einzelknoten ist `correct`, die Tabellen-
    # zeile `insert_table_row`, die Regionsbindung `map`. Sie stehen hier, weil
    # der Aufrufer (q2g.editor_change) seine echte Route uebergibt - sonst waere
    # die Editor-Freigabe nur ueber die generische Engine-Route moeglich.
    '/api/editor/correct': ('correct',),
    '/api/editor/insert-row': ('insert_table_row',),
    '/api/editor/region': ('map',),
    '/api/q2g/confirm': ('map_approve',),
}


def route_for(path):
    """Kanonische Route einer Anfrage; Seiten-Ids werden zu `*` (eine Wahrheit)."""
    import re

    found = re.fullmatch(r'/api/pages/[^/]+/(review|engine)', path or '')
    if found:
        return '/api/pages/*/' + found.group(1)
    return path


def transition_of(action):
    """Der journalisierte Zielzustand einer Aktion (None ohne Zustandswechsel)."""
    entry = TRANSITIONS.get(action)
    return entry['to'] if entry else None


def action_entry(action):
    """Aktion aus der geschlossenen Tabelle; alles andere ist unbekannt (422)."""
    entry = TRANSITIONS.get(action)
    if entry is None:
        problem(422, 'Unbekannte Aktion %r: Default Deny (keine Zustandsregel)' % (action,))
    return entry


def expected_transitions(action, previous_state):
    """Welche Zustandsfolge diese Aktion aus `previous_state` zwingend hat.

    None heisst: die Aktion ist aus diesem Zustand nicht erlaubt. Diese Ableitung
    ist die eine Wahrheit fuer Schreiber (409) und Replay (500 bei Abweichung).
    Aus `revoke_from` wird die Freigabe zuerst widerrufen (`revoked`), aus
    `direct_from` geht es ohne Zwischenschritt direkt in den Zielzustand.
    """
    entry = TRANSITIONS.get(action)
    if entry is None:
        return None
    target = entry['to']
    if target is None:
        return [] if previous_state in entry.get('from', ()) else None
    if previous_state in entry.get('revoke_from', ()):
        return ['revoked', target]
    if previous_state in entry.get('from', ()):
        return [target]
    if previous_state in entry.get('direct_from', ()):
        return [target]
    if previous_state in entry.get('atomic_from', ()):
        return ['confirmed', target]
    return None


def transition_chain(action, previous_state, *, attested=False):
    """Die Zustandsfolge eines erlaubten Uebergangs; sonst 409 mit Grund."""
    entry = action_entry(action)
    chain = expected_transitions(action, previous_state)
    revokes = previous_state in entry.get('revoke_from', ())
    if chain is None or (len(chain) > 1 and not attested and not revokes):
        problem(409, 'Übergang %s aus Zustand %r nicht erlaubt (erlaubt: %s); %s'
                % (action, previous_state, ', '.join(entry['from']),
                   'erst widerrufen' if previous_state in ('approved', 'partial') else 'erst bestätigen'))
    return list(chain)


def check_transition(group, action, *, attested=False):
    """Erlaubt die Zustandstabelle diesen Uebergang? Sonst 409 mit Grund."""
    state = (group or {}).get('state')
    if state not in STATES:
        problem(409, 'Gruppenzustand %r unbekannt; Seite neu laden' % (state,))
    return transition_chain(action, state, attested=attested)


def check_route(route, action):
    """Darf diese Route diese Aktion ueberhaupt fuehren? (Default Deny)"""
    if type(route) is not str or not route:
        problem(422, 'Schreibroute fehlt: Default Deny')
    allowed = ROUTE_ACTIONS.get(route)
    if allowed is None:
        problem(422, 'Unbekannte Schreibroute %r: Default Deny' % (route,))
    action_entry(action)
    if action not in allowed:
        problem(422, 'Aktion %r ist auf %s nicht vorgesehen' % (action, route))
    return True


def reason_required(action):
    """Aktionen mit Pflichtgrund (das Journal darf keinen anonymen Widerruf tragen)."""
    return bool((TRANSITIONS.get(action) or {}).get('reason'))


def check_reason(action, reason):
    """Pflichtgrund pruefen; Rueckgabe ist der bereinigte Grund."""
    value = reason.strip() if type(reason) is str else ''
    if reason_required(action) and not value:
        problem(400, 'Begründung (Pflicht) fehlt für %s' % action)
    if len(value) > 2000:
        problem(400, 'Begründung zu lang')
    return value


def editable(group, action):
    """Zustandssperre aus der Uebergangstabelle (eine Stelle: review_gate)."""
    entry = TRANSITIONS.get(action) or {}
    state = (group or {}).get('state')
    for key in ('from', 'direct_from', 'atomic_from', 'revoke_from'):
        if state in entry.get(key, ()):
            return True
    return False


# --- Koinzidenz: reiner Ablehnungsfilter ----------------------------------
def region_iou(one, two):
    """Intersection over union zweier Bildpixel-Rechtecke in xyxy."""
    width = min(one[2], two[2]) - max(one[0], two[0])
    height = min(one[3], two[3]) - max(one[1], two[1])
    area = lambda box: (box[2] - box[0]) * (box[3] - box[1])
    union = area(one) + area(two) - width * height
    if width <= 0 or height <= 0 or union <= 0:
        return 0.0
    return width * height / union


def region_contains(outer, inner, slack=REGION_EDGE_TOLERANCE_PX):
    """Liegt `inner` ganz in `outer` (mit Slack je Kante)?"""
    if len(outer) != 4 or len(inner) != 4:
        return False
    return (outer[0] - slack <= inner[0] and outer[1] - slack <= inner[1]
            and outer[2] + slack >= inner[2] and outer[3] + slack >= inner[3])


def region_coincident(box, offered, tolerance=REGION_EDGE_TOLERANCE_PX, overlap=REGION_IOU_MIN):
    """True, wenn `box` die angebotene Geometrie ist (Kanten oder Ueberdeckung)."""
    if len(box) != 4 or len(offered) != 4:
        return False
    if max(abs(a - b) for a, b in zip(box, offered)) <= tolerance:
        return True
    return region_iou(box, offered) >= overlap


def region_near(box, offered, tolerance=REGION_NEAR_TOLERANCE_PX):
    """Unbelegte Box gilt als verschobene Kopie: jede Kante <= 4 px daneben."""
    if len(box) != 4 or len(offered) != 4:
        return False
    return max(abs(a - b) for a, b in zip(box, offered)) <= tolerance


def matching_offered(box, offered, tolerance=REGION_EDGE_TOLERANCE_PX, overlap=REGION_IOU_MIN):
    """Die angebotene Box, mit der `box` koinzidiert - oder None."""
    for candidate in offered:
        if region_coincident(box, candidate, tolerance, overlap):
            return candidate
    return None


def independent_box(box, offered):
    """Ist diese Box eine unabhaengige Zeichnung? (False, Grund) wenn nicht.

    Strenge Fassung fuer die Vorschau, die den Beleg ausstellt: Koinzidenz und
    wenige Pixel Verschiebung werden gegen ALLE angebotenen Boxen geprueft,
    Containment nur gegen die Huelle (gegen Teilboxen waere es normal, eine
    gezeichnete Region umschliesst sie).
    """
    if type(offered) not in (list, tuple):
        return False, 'Angebotene Regionen nicht prüfbar'
    hull = offered[0] if offered else None
    # Mehrteilig heisst: mehr als EINE *verschiedene* Box. Huelle und Teilbox eines einzelnen
    # Quellblocks sind identisch - dann gibt es keinen unbelegten Zwischenraum.
    distinct = []
    for candidate in offered:
        if list(candidate) not in [list(seen) for seen in distinct]:
            distinct.append(candidate)
    single_part = len(distinct) <= 1
    for candidate in offered:
        if region_coincident(box, candidate):
            return False, 'identisch mit einer angebotenen Hülle oder Teilbox'
        if region_near(box, candidate):
            return False, 'nur wenige Pixel von einer angebotenen Hülle oder Teilbox entfernt'
    if hull and region_contains(hull, box):
        return False, 'liegt ganz in der angebotenen Hülle'
    # Umschliessen ist erlaubt: die Huelle ist die Blockgeometrie, die Zeichnung ist die
    # menschliche Region darum. Wer den ganzen Absatz umzieht, belegt den Absatz; wer nur
    # einen Teil umzieht, liegt IN der Huelle und wird oben abgelehnt.
    return True, None


def anchor_covers_node(control, blocks, node_id, ids):
    """Deckt ein *gematchter* Textanker den Knotentext mit genau diesen Bloecken vollstaendig?

    Struktur der Gruppenreview: der Anker ist die Bindung aus der PDF-Textebene. Stimmen die
    Blocktexte zusammengenommen wortgleich mit dem Einheitstext ueberein, dann beschreibt die
    Blockbox die Einheit selbst - und nicht eine ungefaehre Fundstelle aus der Extraktion.
    """
    if not isinstance(ids, (list, tuple)) or not ids:
        return False
    anchors = [a for a in (control.get('anchors') or [])
               if a.get('status') == 'matched' and a.get('node_id') == node_id]
    covered = {a.get('block_id') for a in anchors if a.get('block_id')}
    if not covered or set(ids) != covered:
        return False
    nodes = {n.get('id'): n for n in control.get('nodes') or []}
    text = (nodes.get(node_id) or {}).get('text')
    if not text:
        return False
    by_id = {b.get('id'): b for b in blocks or []}
    joined = ' '.join(str((by_id.get(i) or {}).get('text') or '') for i in ids)
    normalize = lambda s: ' '.join(str(s or '').split()).lower()
    return normalize(joined) == normalize(text)


def reject_offered(box, offered, *, attested=False, proposal=False):
    """Die Huelle ist kein Freigabebeleg: Koinzidenz bricht ab (422).

    Ein Vergleichsfehler darf hier nie als 'nichts angeboten' gelesen werden;
    die Beschaffung der angebotenen Boxen muss vorher fail-closed sein.

    `proposal=True` steht fuer `map`: der Schritt bucht hoechstens einen unbelegten
    Vorschlag (`drawn`, `unattested_proposal`) und vergibt nichts. Eine eigene
    Zeichnung am Original kann deckungsgleich mit der angebotenen Huelle oder einer
    Teilbox ausfallen (einzeilige Einheit) - die Geometrie ist dort kein
    Ablehnungsgrund, weil der Journal-Eintrag die Herkunft nennt und `check_origin`
    jede Freigabe an eine attestierte Herkunft bindet.

    Grenze, bewusst dokumentiert: fuer eine *unbelegte* Clientbox einer FREIGABE
    ist der Filter strenger als die Koinzidenz. Eine Verschiebung um 1-4 px (IoU
    faellt unter 0.97) und jede Containment-Beziehung sind Ablehnungsgruende - nur
    ein signierter Beleg (`drawn_attested`) darf so nah an eine angebotene
    Geometrie heran, weil die Vorschau sie dann selbst schon geprueft hat.
    """
    if type(offered) not in (list, tuple):
        problem(503, 'Angebotene Regionen nicht prüfbar: unerwartete Antwort')
    if proposal and not attested:
        return True
    hull = offered[0] if offered else None
    for candidate in offered:
        if region_coincident(box, candidate):
            problem(422, 'Angebotene Hülle/Teilbox ist kein Freigabebeleg; unabhängige Region zeichnen')
        if attested:
            continue
        if region_near(box, candidate):
            problem(422, 'Region ist nur wenige Pixel von einer angebotenen Hülle/Teilbox entfernt; '
                         'das ist keine belegte Zeichnung')
    if not attested and hull and (region_contains(hull, box) or region_contains(box, hull)):
        problem(422, 'Region liegt ganz in der angebotenen Hülle oder umschließt sie; '
                     'das ist keine unabhängige Zeichnung')
    return True


# --- Provenienz und Attestierung ------------------------------------------
def check_origin(origin, action='map_approve'):
    """`region_origin` validieren und die Freigabefaehigkeit an den Beleg binden.

    `offered` ist ein benennbarer, aber kein Beleg. Eine *Freigabe* (`map_approve`)
    verlangt eine attestierte Herkunft; `map` darf weiterhin eine unbelegte Zeichnung
    als Vorschlag buchen.
    """
    if type(origin) is not str or origin not in REGION_ORIGINS:
        problem(400, 'Provenienz der Region fehlt oder ist unbekannt (region_origin)')
    if origin == 'offered':
        problem(422, 'Eine angebotene Hülle ist kein Freigabebeleg; unabhängige Region zeichnen')
    if action in APPROVAL_ACTIONS and origin not in ATTESTED_ORIGINS:
        problem(422, 'Provenienz %r trägt keine Freigabe: eine regionale Freigabe braucht '
                     'einen geprüften Vorschau-Beleg (der Zweischritt map/confirm reicht '
                     'nicht)' % origin)
    return True


def origin_of_claim(claim):
    """Herkunft aus einem *geprueften* Vorschau-Beleg ableiten (drawn_attested/...)."""
    provenance = (claim or {}).get('provenance')
    kind = provenance.get('kind') if type(provenance) is dict else None
    origin = ORIGIN_BY_PROPOSAL.get(kind)
    return ATTESTED_ORIGIN.get(origin)


def check_attestation(claim, origin):
    """Freigabe braucht eine menschliche Attestierung, die an die Vorschau gebunden ist.

    Geprueft werden Actor, Attestierungsflag, Receipt, Revision, Snapshot und die
    Bildbindung - nicht die Pixelgeometrie.
    """
    if type(claim) is not dict:
        problem(422, 'Freigabe ohne Beleg')
    for field in ('run', 'page', 'group', 'revision', 'snapshot', 'receipt', 'bbox', 'hashes', 'provenance'):
        if field not in claim:
            problem(422, 'Freigabe ohne Beleg: %s fehlt' % field)
    provenance = claim['provenance'] or {}
    if type(provenance) is not dict or provenance.get('kind') not in ORIGIN_BY_PROPOSAL:
        problem(422, 'Freigabe ohne dokumentierte Provenienz')
    bare = ORIGIN_BY_PROPOSAL[provenance['kind']]
    if ATTESTED_ORIGIN.get(bare, bare) != origin:
        problem(422, 'Provenienz der Region widerspricht dem Beleg (%s != %s)'
                % (ATTESTED_ORIGIN.get(bare, bare), origin))
    if type(claim.get('revision')) is not int or type(claim.get('snapshot')) is not str:
        problem(422, 'Freigabe ohne Revisionsbindung')
    if not isinstance(claim.get('receipt'), (str, dict)):
        problem(422, 'Freigabe ohne Quittung')
    return True


def check_confirmation(group, action, *, bbox=None, origin=None, claim=None, offered=None,
                       acknowledged=False, require_ack=False, region=False, attested=False):
    """Ein Ort fuer die Schreibentscheidung einer Gruppe.

    Reihenfolge: Zustandsuebergang -> Provenienz -> Attestierung -> Geometrie.
    Der Aufrufer liefert die angebotenen Boxen bereits fail-closed geprueft.
    Rueckgabe ist die zu journalisierende Zustandsfolge.
    """
    chain = check_transition(group, action, attested=attested or claim is not None)
    if region:
        check_origin(origin, action)
        if bbox is None:
            problem(422, 'Freigabe ohne Region')
        # Der Huelle-Filter betrifft gezeichnete Regionen. Eine gebundene
        # Referenz/ein gebundener Anker traegt seine Unabhaengigkeit ueber IDs und
        # Hashes (check_attestation), nicht ueber gezeichnete Pixel.
        if offered is not None and origin in ('drawn', 'drawn_attested'):
            # `map` bucht nur einen unbelegten Vorschlag; die Freigabe haengt an der
            # attestierten Herkunft (check_origin) und nicht an Pixeln.
            reject_offered(bbox, offered, attested=origin == 'drawn_attested',
                           proposal=action == 'map')
    if claim is not None:
        check_attestation(claim, origin)
    if action == 'approve' and require_ack and not acknowledged:
        problem(409, 'Missing region evidence must be explicitly acknowledged')
    return chain


# --- Journal-Ehrlichkeit: Pflichtfelder eines Gruppenereignisses -----------
def check_state_fields(event, operation=None):
    """Zustandsfelder eines Ereignisses/Items gegen die Tabelle pruefen.

    Drei Faelle:

    * Einzelereignis: `transitions` ist genau die erwartete Folge und
      `state_after` ihr Ende.
    * Ereignis ohne Zustandswechsel (`hint`, `to=None`): `transitions` ist leer
      UND `state_after == previous_state`. Eine erfundene Stufe ohne Schritt
      (frueher: `['']`/`state_after=approved` bei leerer Kette) wird 500.
    * Sammelereignis (`state_scope='per_item'`): das Ereignis selbst behauptet
      KEINEN Zustandswechsel (`transitions == []`, `state_after == previous`),
      jedes Item traegt seine eigene, hier validierte Kette.
    """
    if type(event) is not dict:
        problem(500, 'Journalereignis ist kein Objekt')
    previous, after = event.get('previous_state'), event.get('state_after')
    if previous not in STATES or after not in STATES:
        problem(500, 'Journalereignis ohne gültigen Zustand (previous_state/state_after)')
    transitions = event.get('transitions')
    if type(transitions) is not list or any(step not in STATES for step in transitions):
        problem(500, 'Journalereignis ohne gültige transitions[]')
    operation = operation or event.get('operation')
    if event.get('state_scope') == 'per_item':
        items = event.get('items')
        if type(items) is not list or not items:
            problem(500, 'Sammelereignis mit state_scope=per_item ohne Items')
        if transitions or after != previous:
            problem(500, 'Sammelereignis mit state_scope=per_item darf selbst keinen '
                         'Zustandswechsel behaupten (transitions=%r, %s -> %s)'
                         % (transitions, previous, after))
        for item in items:
            check_state_fields(item, operation)
        return True
    if event.get('state_scope') not in (None, 'event'):
        problem(500, 'Journalereignis mit unbekanntem state_scope %r' % (event.get('state_scope'),))
    expected = expected_transitions(operation, previous)
    if expected is None:
        problem(500, 'Journalereignis mit unerlaubter Zustandsfolge (%s aus %s)' % (operation, previous))
    if transitions != expected:
        problem(500, 'Journalereignis: transitions[] %r widerspricht %s aus %s (erwartet %r)'
                % (transitions, operation, previous, expected))
    if transitions:
        if transitions[-1] != after:
            problem(500, 'Journalereignis: state_after %r ist nicht das Ende der transitions %r'
                    % (after, transitions))
    elif after != previous:
        # Leere Kette = kein Zustandswechsel. `state_after` darf nicht davon
        # abweichen; sonst committet der Schreiber eine Stufe, die nie
        # stattgefunden hat, und der Replay stirbt danach mit 500.
        problem(500, 'Journalereignis ohne Zustandswechsel: state_after %r != previous_state %r'
                % (after, previous))
    if operation == 'approve' and previous == 'pending':
        # Der direkte Schritt pending -> approved ist nur der quittierte
        # Quellenmangel; er muss im Ereignis benannt sein (kein stiller Sprung).
        cause = event.get('cause') if type(event.get('cause')) is dict else {}
        if event.get('ack_missing_source') is not True or cause.get('kind') != 'approval_without_source':
            problem(500, 'Freigabe aus pending ohne Quellenquittung (ack_missing_source/'
                         'cause=approval_without_source fehlt)')
    return True


def check_event(event, operation=None):
    """Schreiberseitige Pflichtfelder und Zustandsfolge eines Gruppenereignisses.

    Der Reader prueft zusaetzlich die Kette gegen den Replayzustand; hier wird
    verhindert, dass ein Ereignis ohne Zustandsfelder ueberhaupt veroeffentlicht
    wird (das war der Bypass: Freigabe ohne actor/human_confirmed/region_origin).
    """
    check_state_fields(event, operation)
    if type(event.get('actor')) is not str or not event['actor'].strip():
        problem(500, 'Journalereignis ohne actor')
    if type(event.get('human_confirmed')) is not bool:
        problem(500, 'Journalereignis ohne human_confirmed')
    if type(event.get('cause')) is not dict:
        problem(500, 'Journalereignis ohne cause')
    if type(event.get('schema')) is not str or not event['schema']:
        problem(500, 'Journalereignis ohne schema')
    return True
