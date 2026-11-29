"""Sign a finished viewing order from read-only observation evidence."""
import json
from dataclasses import asdict, dataclass

from app.archive.provenance import freeze_origin
from app.program.session import get_session, identifier
from app.viewing.client import read_viewing_evidence


@dataclass(frozen=True)
class ViewingArtifact:
    number: str
    viewing: str
    session: str
    revision: int
    picture: str
    start: int
    end: int
    segments: list[dict]


def _stored_artifact(db, viewing):
    row = db.execute(
        'SELECT artifact FROM viewing_artifacts WHERE viewing = ?', (viewing,)
    ).fetchone()
    if row is None:
        return None
    return json.loads(row['artifact'])


def issue_viewing(db, source, viewing):
    identifier(viewing)
    with db:
        db.execute('BEGIN IMMEDIATE')
        stored = _stored_artifact(db, viewing)
        if stored is not None:
            return {'viewing': viewing, 'state': 'issued', 'artifact': stored}
    evidence = read_viewing_evidence(source, viewing)
    if evidence is None:
        return {'viewing': viewing, 'state': 'pending', 'artifact': None}
    try:
        artifact = _verify(db, viewing, evidence)
    except (LookupError, ValueError, TypeError, KeyError):
        return {'viewing': viewing, 'state': 'pending', 'artifact': None}
    with db:
        db.execute('BEGIN IMMEDIATE')
        stored = _stored_artifact(db, viewing)
        if stored is not None:
            return {'viewing': viewing, 'state': 'issued', 'artifact': stored}
        db.execute(
            'INSERT INTO viewing_artifacts(viewing, artifact) VALUES (?, ?)',
            (viewing, json.dumps(artifact)),
        )
    return {'viewing': viewing, 'state': 'issued', 'artifact': artifact}


class _Observation:
    def __init__(self, segment, session):
        self.screen = segment['screen']
        self.revision = segment['revision']
        self.picture = segment['picture']
        self.artwork = segment['artwork']
        self.viewport = segment['viewport']
        self.occurrence = segment['occurrence']
        self.session = session


def _verify(db, viewing, evidence):
    show = get_session(db, evidence['session'])
    screens = set(show.screens_by_name())
    segments = []
    previous_to = None
    for segment in evidence['segments']:
        if segment['screen'] not in screens:
            raise ValueError('viewing_unknown_screen')
        if previous_to is not None and segment['from'] != previous_to:
            raise ValueError('viewing_segment_gap')
        previous_to = segment['to']
        origin = freeze_origin(db, _Observation(segment, evidence['session']))
        segments.append({
            'from': segment['from'],
            'to': segment['to'],
            'screen': segment['screen'],
            'occurrence': origin.occurrence,
            'action': segment['action'],
            'revision': origin.revision,
            'picture': origin.picture,
            'artwork': origin.artwork,
        })
    artifact = ViewingArtifact(
        'viewing:' + viewing, viewing, evidence['session'], evidence['revision'],
        evidence['picture'], evidence['start'], evidence['end'], segments,
    )
    return asdict(artifact)
