"""Rebuild the unbroken actual-display chain covering a finished viewing order."""
from app.display.receipts import get_receipt
from app.viewing.ledger import get_order

_SCREEN_EVENTS = ('present', 'reopen')


def _presentation(device_db, screen, action):
    if action is None:
        return None
    return get_receipt(device_db, screen, action).presentation


def _matches(device_db, screen, action, order):
    presentation = _presentation(device_db, screen, action)
    return presentation is not None and (
        presentation['session'], presentation['revision'], presentation['picture']
    ) == (order.session, order.revision, order.picture)


def _segment(device_db, screen, action, begin, end):
    presentation = get_receipt(device_db, screen, action).presentation
    return {
        'from': begin,
        'to': end,
        'screen': screen,
        'occurrence': presentation['occurrence'],
        'action': action,
        'revision': presentation['revision'],
        'picture': presentation['picture'],
        'artwork': presentation['artwork'],
        'viewport': presentation['viewport'],
    }


def build_evidence(device_db, viewing):
    order = get_order(device_db, viewing)
    base = {
        'viewing': order.viewing,
        'session': order.session,
        'revision': order.revision,
        'picture': order.picture,
        'screens': list(order.screens),
        'start': order.start,
        'end': order.end,
    }
    if order.end is None:
        return {**base, 'segments': []}

    actions = {screen: None for screen in order.screens}
    prior = device_db.execute(
        'SELECT kind, screen, action FROM screen_ledger WHERE seq < ? ORDER BY seq',
        (order.start,),
    ).fetchall()
    for row in prior:
        if row['screen'] not in actions or row['kind'] not in _SCREEN_EVENTS:
            continue
        actions[row['screen']] = row['action'] if row['kind'] == 'present' else None

    holder = next(
        (screen for screen in order.screens
         if _matches(device_db, screen, actions[screen], order)),
        None,
    )
    if holder is None:
        raise ValueError('viewing_chain_broken')
    holder_action = actions[holder]
    segment_from = order.start
    segments = []

    rows = device_db.execute(
        'SELECT seq, kind, screen, action FROM screen_ledger WHERE seq > ? AND seq < ? ORDER BY seq',
        (order.start, order.end),
    ).fetchall()
    for row in rows:
        screen, kind, action = row['screen'], row['kind'], row['action']
        if screen not in actions or kind not in _SCREEN_EVENTS:
            continue
        actions[screen] = action if kind == 'present' else None
        if screen != holder:
            continue
        # The holder's own face changed at this boundary: the previous segment ends here.
        segments.append(_segment(device_db, holder, holder_action, segment_from, row['seq']))
        if _matches(device_db, holder, actions[holder], order):
            holder_action = actions[holder]
        else:
            other = next(name for name in order.screens if name != holder)
            if not _matches(device_db, other, actions[other], order):
                raise ValueError('viewing_chain_broken')
            holder, holder_action = other, actions[other]
        segment_from = row['seq']

    if not _matches(device_db, holder, holder_action, order):
        raise ValueError('viewing_chain_broken')
    segments.append(_segment(device_db, holder, holder_action, segment_from, order.end))
    return {**base, 'segments': segments}
