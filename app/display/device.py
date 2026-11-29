from dataclasses import dataclass

from app.viewing.faces import guard_reopen
from app.viewing.ledger import append_entry


@dataclass(frozen=True)
class DeviceSession:
    screen: str
    epoch: int
    readable: bool
    sequence: int
    current_action: str | None


def read_device_state(db, screen):
    row = db.execute(
        'SELECT epoch, readable, sequence, current_action FROM devices WHERE screen = ?',
        (screen,),
    ).fetchone()
    if row is None:
        return DeviceSession(screen, 1, True, 0, None)
    return DeviceSession(screen, row['epoch'], bool(row['readable']), row['sequence'], row['current_action'])


def reopen_device(db, screen):
    with db:
        db.execute('BEGIN IMMEDIATE')
        guard_reopen(db, screen)
        db.execute(
            '''INSERT INTO devices(screen, epoch, readable, sequence) VALUES (?, 2, 1, 0)
               ON CONFLICT(screen) DO UPDATE SET epoch = devices.epoch + 1,
                 readable = 1, current_action = NULL''',
            (screen,),
        )
        append_entry(db, 'reopen', screen, None)
        return read_device_state(db, screen)


def set_readable(db, screen, readable):
    if type(readable) is not bool:
        raise ValueError('readable_must_be_boolean')
    with db:
        db.execute('BEGIN IMMEDIATE')
        db.execute(
            '''INSERT INTO devices(screen, epoch, readable, sequence) VALUES (?, 1, ?, 0)
               ON CONFLICT(screen) DO UPDATE SET readable = excluded.readable''',
            (screen, int(readable)),
        )
        return read_device_state(db, screen)
