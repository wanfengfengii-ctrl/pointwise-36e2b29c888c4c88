"""Persistent screen ledger and viewing order storage (screen-side database)."""
import json
from dataclasses import dataclass

from app.program.session import Conflict


@dataclass(frozen=True)
class ViewingOrder:
    viewing: str
    session: str
    revision: int
    picture: str
    screens: tuple
    start: int
    end: int | None


def append_entry(db, kind, screen, action):
    """Append a screen event and return its monotonic sequence boundary."""
    cursor = db.execute(
        'INSERT INTO screen_ledger(kind, screen, action) VALUES (?, ?, ?)',
        (kind, screen, action),
    )
    return cursor.lastrowid


def _order_row(row):
    return ViewingOrder(
        viewing=row['viewing'], session=row['session'], revision=row['revision'],
        picture=row['picture'], screens=tuple(json.loads(row['screens'])),
        start=row['start'], end=row['end'],
    )


def get_order(db, viewing):
    row = db.execute(
        'SELECT * FROM viewing_orders WHERE viewing = ?', (viewing,)
    ).fetchone()
    if row is None:
        raise LookupError('unknown_viewing')
    return _order_row(row)


def get_active_order(db):
    row = db.execute('SELECT * FROM viewing_orders WHERE end IS NULL').fetchone()
    if row is None:
        return None
    return _order_row(row)


def insert_order(db, viewing, session, revision, picture, screens, start):
    db.execute(
        '''INSERT INTO viewing_orders(viewing, session, revision, picture, screens, start, end)
           VALUES (?, ?, ?, ?, ?, ?, NULL)''',
        (viewing, session, revision, picture, json.dumps(list(screens)), start),
    )


def finish_order(db, viewing, end):
    update = db.execute(
        'UPDATE viewing_orders SET end = ? WHERE viewing = ? AND end IS NULL',
        (end, viewing),
    )
    if update.rowcount != 1:
        raise Conflict('viewing_not_active')
