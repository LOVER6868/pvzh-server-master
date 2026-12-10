"""Compact, optional native recorder observations; never an authority on outcomes.
No new endpoints, Redis keys, raw replays, client identity fields or per-poll writes.
"""
import os
import json
import re

HEADER = 'X-PvZH-MatchRecorder'
SIDES = ('Plants', 'Zombies')
STATUS = frozenset(('disabled', 'ready', 'active', 'sealed', 'failed'))
NUM = re.compile(r'(?:-1|0|[1-9][0-9]{0,6})\Z')


def enabled():
    return os.environ.get('PVZH_MATCH_RECORDER_REPORTS', '1') == '1'


def parse(value):
    if not isinstance(value, str) or not 1 <= len(value) <= 255:
        return None
    parts = value.split('|')
    if len(parts) != 14 or parts[0] != '1' or parts[1] not in STATUS:
        return None
    if any(not NUM.fullmatch(x) for x in parts[2:]):
        return None
    flags, turn, boundary, records, snapshots, gaps, *heroes = map(int, parts[2:])
    if not (0 <= flags <= 3 and -1 <= turn <= 1000000 and -1 <= boundary <= 1000000
            and all(0 <= x <= 1000000 for x in (records, snapshots, gaps))
            and all(-1 <= x <= 1000000 for x in heroes)):
        return None
    status = parts[1]
    if status in ('disabled', 'ready') and (turn != -1 or boundary != -1 or any((records, snapshots, gaps)) or any(x != -1 for x in heroes)):
        return None
    if status == 'disabled' and flags:
        return None
    if not snapshots and (boundary != -1 or any(x != -1 for x in heroes)):
        return None
    if snapshots and (not flags & 1 or boundary < 0):
        return None
    result = {'source': 'native-recorder', 'confidence': 'client-reported', 'protocol': 1,
              'status': status, 'runtimeCheckpointsConfigured': bool(flags & 1),
              'customComponentsPresent': bool(flags & 2), 'observedRecordCount': records,
              'checkpointCount': snapshots, 'captureGaps': gaps}
    if turn >= 0:
        result['turn'] = turn
    if snapshots:
        result['stockBoundary'] = boundary
        result['heroes'] = {side: {k:v for k,v in zip(('health','resources','meter'),heroes[i*3:i*3+3]) if v >= 0}
                            for i,side in enumerate(SIDES)}
    return result


def metadata(web=False):
    return {'schemaVersion': 1, 'scope': 'latest-client-observation',
            'participants': {side: {'source': 'web-simulator' if web else 'unreported'} for side in SIDES}}


def merge(meta, side, value, web=False):
    if side not in SIDES or not isinstance(meta, dict):
        return
    current = meta['participants'][side]
    if web:
        meta['participants'][side] = {'source': 'web-simulator'}
        return
    if current.get('source') == 'web-simulator':
        return
    new = parse(value)
    if new is None:
        return  # absence is unknown, not proof of an absent module
    if current.get('source') == 'native-recorder':
        # Network requests can finish out of order; do not regress evidence.
        if new['observedRecordCount'] < current['observedRecordCount'] or new['checkpointCount'] < current['checkpointCount'] or new['captureGaps'] < current['captureGaps']:
            return
        if current['status'] in ('active','sealed','failed') and new['status'] in ('ready','disabled'):
            return
        if current['status'] in ('sealed','failed') and new['status'] not in ('sealed','failed'):
            return
        if current.get('stockBoundary', -1) > new.get('stockBoundary', -1):
            return
    meta['participants'][side] = new


def fit(record, max_bytes):
    """Prefer existing match summaries/command streams to optional metadata."""
    if 'matchRecorder' in record and len(json.dumps(record,separators=(',',':'),ensure_ascii=True).encode()) > max_bytes:
        record.pop('matchRecorder',None)
