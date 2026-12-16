"""Bounded capture and export of completed Casual balance summaries."""
import hmac
import json
import logging
import os
import re
import time
from display_names import native_display_name
from collections import OrderedDict
from threading import Lock

from flask import request
import match_recorder_report as recorder
import balance_recording

_TOKEN = os.environ.get('PVZH_BALANCE_TOKEN', '')
_outbox = None
if _TOKEN and os.environ.get('PVZH_BALANCE_DURABLE') == '1':
    import balance_outbox as _outbox
_MATCH_ID = re.compile(r'[0-9a-f]{32}')
_FINGERPRINT = re.compile(r'[0-9a-f]{64}')
_LIMIT = 256
_MAX_BYTES = 8192
_ACTIVE_TTL = 3600
_active = OrderedDict()
_completed = OrderedDict()
_lock = Lock()
_log = logging.getLogger(__name__)



def start(match_id, first, second, ruleset, *, replay_setup=None, match_type='casual', profile=None, assumed_card_data=None, native_initial=None):
    if not _TOKEN or not balance_recording.match_accepting(match_id):
        return
    try:
        now = time.time()
        record = {
            'schemaVersion': 1, 'matchId': match_id, 'source': 'server_pvp',
            'matchType': match_type, 'startedAt': now, 'winner': None,
            'rulesetId': ruleset if _FINGERPRINT.fullmatch(ruleset) else None,
            'players': [{
                'faction': data['Faction'], 'heroId': data['HeroId'],
                'deck': data['Deck']['main'], 'superpowers': data['Deck']['super'],
                'displayName': native_display_name(data),
            } for data in (first, second)],
        }
        if assumed_card_data is not None:
            record['cardDataAttribution'] = {'fingerprint': assumed_card_data, 'kind': 'unverified-pool'}
        if profile is not None:
            record['hybridProfile'] = profile
        if replay_setup is not None:
            record['replaySetup'] = replay_setup
            if len(json.dumps(record, separators=(',', ':')).encode()) > _MAX_BYTES - 256:
                record.pop('replaySetup')
        if len(json.dumps(record, separators=(',', ':')).encode()) > _MAX_BYTES:
            return
        # Raw models contain persona identifiers: opt in on private test servers only.
        if os.environ.get('PVZH_BALANCE_NATIVE_INITIAL') == '1' and isinstance(native_initial, dict):
            wire = {k: native_initial.get(k) for k in ('entityModel', 'rngSeedData')}
            if all(isinstance(v, str) and v for v in wire.values()):
                record['nativeInitial'] = wire
                if len(json.dumps(record, separators=(',', ':')).encode()) > _MAX_BYTES:
                    record.pop('nativeInitial')
                    _log.warning('Native initialization exceeds Balance staging limit; retaining summary')
        if recorder.enabled():
            record['matchRecorder'] = recorder.metadata()
        with _lock:
            if match_id not in _active and match_id not in _completed:
                _active[match_id] = record
                if len(_active) > _LIMIT:
                    _active.popitem(last=False)
    except Exception:
        _log.exception('Could not stage Casual balance summary')


def observe_recorder(match_id, faction, *, web=False):
    """Called only after existing match/participant validation. Best effort."""
    if not _TOKEN or not recorder.enabled() or not match_id or faction not in recorder.SIDES:
        return
    value = None if web else request.headers.get(recorder.HEADER)
    if not web and not value:
        return
    try:
        with _lock:
            record = _active.get(match_id)
            if record is None or time.time()-record['startedAt'] > _ACTIVE_TTL:
                return
            meta = record.get('matchRecorder')
            if meta is not None:
                recorder.merge(meta, faction, value, web=web)
    except Exception:
        # An optional observation may never break a gameplay request.
        _log.debug('Could not update MatchRecorder observation')


def finish(match_id, reason='client_completion', winner=None, conceded_by=None, commands=None):
    if not _TOKEN:
        return
    try:
        with _lock:
            record = _active.get(match_id)
            now = time.time()
            if record is None:return
            # Keep the staged record if policy storage is temporarily unavailable.
            policy=balance_recording.status()
            _active.pop(match_id,None)
            if now - record['startedAt'] > _ACTIVE_TTL or policy['paused'] or record['startedAt']<policy['cutoff']:
                return
            record['finishedAt'] = now
            record['completionReason'] = reason
            if commands is not None:
                record['replayCommands'] = commands
            if conceded_by in ('Plants', 'Zombies'):
                record['concededBy'] = conceded_by
                record['winner'] = 'Plants' if conceded_by == 'Zombies' else 'Zombies'
                record['winnerConfidence'] = 'accepted_concession'
            elif winner is not None:
                record['winner'] = winner
                record['winnerConfidence'] = 'client_reported'
            if _outbox is None:
                if len(_completed) >= _LIMIT:
                    _log.warning('Casual balance buffer full; dropping new summary')
                    return
                _completed[match_id] = record
                return
        limit = getattr(_outbox, 'MAX_BYTES', 56*1024)
        if 'nativeInitial' in record and len(json.dumps(record, separators=(',', ':'), ensure_ascii=True).encode()) > limit:
            record.pop('nativeInitial')
            _log.warning('Native initialization exceeds Balance export limit; retaining command stream')
        recorder.fit(record,limit)
        _outbox.enqueue(record)
    except Exception:
        _log.exception('Could not finalize Casual balance summary')


def enabled():
    return bool(_TOKEN)


def authorized():
    supplied = request.headers.get('Authorization', '').encode()
    return _TOKEN and hmac.compare_digest(supplied, ('Bearer ' + _TOKEN).encode())


def download():
    if not authorized():
        return {}, 404
    if _outbox is not None:
        try:
            records = _outbox.read()
        except _outbox.RedisError:
            return {}, 503, {'Retry-After': '5'}
    else:
        with _lock:
            records = list(_completed.values())[:8]
    return {'records': records}, 200, {'Cache-Control': 'no-store'}


def acknowledge(match_id):
    import owner_auth
    if not authorized() or not _MATCH_ID.fullmatch(match_id):
        return {}, 404
    if owner_auth.hosted() and not owner_auth.ack_authorized():return {"error":"Owner password required to acknowledge exported records"},403
    if _outbox is not None:
        try:
            _outbox.acknowledge(match_id)
        except _outbox.RedisError:
            return {}, 503, {'Retry-After': '5'}
    else:
        with _lock:
            _completed.pop(match_id, None)
    return {}, 200, {'Cache-Control': 'no-store'}


def manifest():
    if not authorized(): return {},404
    try:
        if _outbox is not None: matches=_outbox.manifest()
        else:
            with _lock: matches=[{'matchId':i} for i in list(_completed)[:8]]
        return {'matches':matches},200,{'Cache-Control':'no-store'}
    except Exception:
        _log.exception('Balance manifest unavailable');return {},503


def get_record(match_id):
    if not authorized() or not _MATCH_ID.fullmatch(match_id): return {},404
    try:
        if _outbox is not None: record=_outbox.get(match_id)
        else:
            with _lock: record=_completed.get(match_id)
        return ({'record':record},200,{'Cache-Control':'no-store'}) if record is not None else ({},404)
    except Exception:
        _log.exception('Balance read unavailable');return {},503


def acknowledge_batch():
    import owner_auth
    if not authorized(): return {},404
    if owner_auth.hosted() and not owner_auth.ack_authorized():return {"error":"Owner password required to acknowledge exported records"},403
    body=request.get_json(silent=True)
    ids=body.get('matchIds') if isinstance(body,dict) else None
    if not isinstance(ids,list) or len(ids)>32 or any(not isinstance(i,str) or not _MATCH_ID.fullmatch(i) for i in ids): return {},400
    for i in ids:
        result=acknowledge(i)
        if result[1]!=200: return result
    return {'acknowledged':len(ids)},200,{'Cache-Control':'no-store'}


def storage():
    if not authorized(): return {},404
    try:
        if _outbox is not None: result=_outbox.storage()
        else:
            with _lock: result={'records':len(_completed),'limit':_LIMIT}
        return result,200,{'Cache-Control':'no-store'}
    except Exception:
        _log.exception('Balance storage unavailable');return {},503


def purge():
    # Separate opt-in administrative credential. No active session keys touched.
    admin=os.environ.get('PVZH_BALANCE_ADMIN_TOKEN','')
    import owner_auth
    if owner_auth.hosted():
        if not owner_auth.authorized():return {},404
    elif not admin or not hmac.compare_digest(request.headers.get('Authorization','').encode(),('Bearer '+admin).encode()): return {},404
    body=request.get_json(silent=True)
    if not isinstance(body,dict) or body.get('confirmation')!='DELETE' or type(body.get('olderThanSeconds')) is not int or not 0<=body['olderThanSeconds']<=315360000: return {},400
    cutoff=time.time()-body['olderThanSeconds']
    try:
        if _outbox is not None: removed=_outbox.purge_before(cutoff)
        else:
            with _lock:
                ids=[i for i,v in _completed.items() if v['finishedAt']<=cutoff]
                for i in ids: del _completed[i]
                removed=len(ids)
        return {'removed':removed},200,{'Cache-Control':'no-store'}
    except Exception:
        _log.exception('Balance purge unavailable');return {},503
