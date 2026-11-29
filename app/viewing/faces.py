"""Actual screen faces and viewing protection guards."""
import json
from dataclasses import dataclass

from app.program.session import Conflict
from app.viewing.ledger import get_active_order


@dataclass(frozen=True)
class PageTarget:
    screens: tuple
    session: str
    revision: int
    picture: str


def current_face(db, screen):
    """Return the actual current presentation of a screen as a plain dict.

    Readability does not change the physical face: only a confirmed
    presentation or a device reopen does.
    """
    row = db.execute(
        '''SELECT receipts.presentation
           FROM devices JOIN receipts
             ON devices.current_action = receipts.action AND devices.screen = receipts.screen
           WHERE devices.screen = ?''',
        (screen,),
    ).fetchone()
    if row is None:
        return None
    return json.loads(row['presentation'])


def _shows_page(face, session, revision, picture):
    return (
        face is not None
        and face['session'] == session
        and face['revision'] == revision
        and face['picture'] == picture
    )


def _active_target(db, screen):
    """Return the active viewing if it protects this screen, otherwise None."""
    order = get_active_order(db)
    if order is None or screen not in order.screens:
        return None
    return order


def guard_presentation(db, screen, target):
    """Reject a first presentation that would leave both screens without the page."""
    order = _active_target(db, screen)
    if order is None:
        return
    if target.session == order.session and target.revision == order.revision \
            and target.picture == order.picture:
        return
    other = next(name for name in order.screens if name != screen)
    if not _shows_page(current_face(db, other), order.session, order.revision, order.picture):
        raise Conflict('viewing_page_unprotected')


def guard_reopen(db, screen):
    """Reject a clear/reopen that would leave both screens without the page."""
    order = _active_target(db, screen)
    if order is None:
        return
    if not _shows_page(current_face(db, screen), order.session, order.revision, order.picture):
        return
    other = next(name for name in order.screens if name != screen)
    if not _shows_page(current_face(db, other), order.session, order.revision, order.picture):
        raise Conflict('viewing_page_unprotected')


def held_screen(db, order):
    """Return one registered screen currently showing the protected page, or None."""
    for screen in order.screens:
        if _shows_page(current_face(db, screen), order.session, order.revision, order.picture):
            return screen
    return None


def page_visible(db, screens, session, revision, picture):
    """Whether any of the given screens actually shows the specified page."""
    return held_screen(db, PageTarget(tuple(screens), session, revision, picture)) is not None
