"""Read viewing evidence through the read-only observation endpoint."""
import http.client
import json
from urllib.parse import urlencode
from urllib.request import ProxyHandler, build_opener


def read_viewing_evidence(source, viewing):
    url = source.rstrip('/') + '/viewing/evidence?' + urlencode({'viewing': viewing})
    try:
        with build_opener(ProxyHandler({})).open(url, timeout=15) as response:
            if response.status != 200:
                return None
            evidence = json.load(response)
    except (OSError, http.client.HTTPException, ValueError, TypeError, AttributeError):
        return None
    if not isinstance(evidence, dict) or evidence.get('viewing') != viewing:
        return None
    if evidence.get('end') is None:
        return None
    if not _valid_boundaries(evidence):
        return None
    segments = evidence.get('segments')
    if not isinstance(segments, list) or not segments:
        return None
    checked = []
    for segment in segments:
        if not _valid_segment(segment, evidence):
            return None
        checked.append(segment)
    if any(checked[i]['to'] != checked[i + 1]['from'] for i in range(len(checked) - 1)):
        return None
    if checked[0]['from'] != evidence['start'] or checked[-1]['to'] != evidence['end']:
        return None
    return evidence


def _valid_boundaries(evidence):
    start, end = evidence.get('start'), evidence.get('end')
    return type(start) is int and type(end) is int and start < end


def _valid_segment(segment, evidence):
    if not isinstance(segment, dict):
        return False
    required = {'from', 'to', 'screen', 'occurrence', 'action', 'revision', 'picture', 'artwork'}
    if not required <= set(segment):
        return False
    if any(type(segment[key]) is not int or segment[key] <= 0
           for key in ('from', 'to', 'occurrence', 'revision')):
        return False
    if segment['from'] >= segment['to']:
        return False
    if any(not isinstance(segment[key], str) or not segment[key]
           for key in ('screen', 'action', 'picture', 'artwork')):
        return False
    if (segment['revision'], segment['picture']) != (evidence['revision'], evidence['picture']):
        return False
    if segment['screen'] not in evidence.get('screens', []):
        return False
    return True
