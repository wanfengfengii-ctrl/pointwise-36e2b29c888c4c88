"""Viewing order lifecycle: start, finish and read-only evidence."""
from app.program.session import Conflict, get_session, identifier
from app.viewing.faces import page_visible
from app.viewing.ledger import (
    append_entry, finish_order, get_active_order, get_order, insert_order,
)


def _positive_revision(value):
    if type(value) is not int or value <= 0:
        raise ValueError('invalid_revision')
    return value


def start_viewing(program_db, device_db, viewing, session, revision, picture):
    identifier(viewing)
    identifier(session)
    revision = _positive_revision(revision)
    identifier(picture)
    show = get_session(program_db, session)
    if show.state == 'closed':
        raise Conflict('session_closed')
    screens = tuple(show.screens_by_name())
    with device_db:
        device_db.execute('BEGIN IMMEDIATE')
        try:
            existing = get_order(device_db, viewing)
        except LookupError:
            existing = None
        if existing is not None:
            if (existing.session, existing.revision, existing.picture) != (session, revision, picture):
                raise Conflict('viewing_conflict')
            return {
                'viewing': existing.viewing, 'session': existing.session,
                'revision': existing.revision, 'picture': existing.picture,
                'start': existing.start,
            }
        active = get_active_order(device_db)
        if active is not None:
            raise Conflict('viewing_already_active')
        if not page_visible(device_db, screens, session, revision, picture):
            raise Conflict('viewing_page_not_visible')
        start = append_entry(device_db, 'viewing_start', screens[0], None)
        insert_order(device_db, viewing, session, revision, picture, screens, start)
        return {
            'viewing': viewing, 'session': session, 'revision': revision,
            'picture': picture, 'start': start,
        }


def finish_viewing(device_db, viewing):
    identifier(viewing)
    with device_db:
        device_db.execute('BEGIN IMMEDIATE')
        order = get_order(device_db, viewing)
        if order.end is not None:
            return {'viewing': viewing, 'start': order.start, 'end': order.end}
        end = append_entry(device_db, 'viewing_finish', order.screens[0], None)
        finish_order(device_db, viewing, end)
        return {'viewing': viewing, 'start': order.start, 'end': end}
