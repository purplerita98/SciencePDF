"""Bounded deterministic routing. A review hint is not an inference request."""

def escalation(hints):
    if any(h['type']=='render_binding' for h in hints):
        return None,None
    for h in hints:
        if h.get('bbox') and h['type'] in {'table_shape_mismatch','table_missing','scan_table_missing','scan_table_shape_mismatch'}:
            return None,h
    for h in hints:
        # Native labels already provide task-A evidence. Never transcribe math from this box.
        if h['type']=='table_missing' and h.get('bbox'):
            return None,h
    for h in hints:
        if h['type'] in {'formula_incomplete','table_shape_mismatch','scan_table_shape_mismatch'}:
            return h['type'],None
    return None,None
