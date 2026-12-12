"""Local, operator-only spectator pilot. Full deterministic inputs are SECRET.
No public endpoints, player auth, mutation, ACKs, or liveness refresh.
Single worker bounded discovery/cache; Redis remains the command authority.
Full-state public/invite viewing requires explicit participant authorization.
"""
import copy
import hmac
import json
import os
import re
import time
from collections import OrderedDict
from threading import RLock
from flask import Blueprint, request
from utils import r

bp = Blueprint('spectator', __name__, url_prefix='/spectator/v1')
MAX_MATCHES = 16

def match_limit():
    try:return max(1,min(128,int(os.environ.get('PVZH_SPECTATOR_MAX_MATCHES','64' if operator_enabled() else str(MAX_MATCHES)))))
    except ValueError:return MAX_MATCHES
MAX_SETUP = 48 * 1024
MAX_COMMANDS = 2048
BATCH = 32
CACHE_SECONDS = 2
MAX_AGE = 7200
ORIGINS = ('http://127.0.0.1:8765', 'http://localhost:8765')
WEB_ID = re.compile(r'[0-9a-f]{24}\Z')
NATIVE_ID = re.compile(r'[0-9a-f]{32}\Z')
HEX = re.compile(r'[0-9a-f]{64}\Z')
VERSION = re.compile(r'(?:stock|custom|[pv]-[0-9a-f]{64})\Z')
_entries = OrderedDict()
_lock = RLock()


def operator_enabled():
    return (os.environ.get('PVZH_CLOUD_PRODUCTION')=='1' and
            os.environ.get('PVZH_HOSTED_OPERATOR_SPECTATOR')=='1' and
            os.environ.get('PVZH_CURSOR_RELAY')=='1' and
            len(os.environ.get('PVZH_BALANCE_TOKEN',''))>=24)

def local_operator_enabled():
    return (os.environ.get('PVZH_CLOUD_PRODUCTION') != '1'
            and os.environ.get('PVZH_SPECTATOR_LOCAL') == '1'
            and len(os.environ.get('PVZH_SPECTATOR_TOKEN', '')) >= 32)

def enabled():
    import anonymous_matchmaking as A
    if os.environ.get('PVZH_CLOUD_PRODUCTION') == '1':
        return operator_enabled() or (A.hosted_spectator() and A.enabled())
    return local_operator_enabled() or (os.environ.get('PVZH_SPECTATOR_LOCAL','1') == '1' and A.enabled())


def origin_ok():
    origin=request.headers.get('Origin')
    # Native viewers do not send Origin. CORS is not authentication; bearer grants
    # still apply. Explicitly configure deployed HTTPS website origins, never '*'.
    if origin is None:return True
    extra={x.strip() for x in os.environ.get('PVZH_SPECTATOR_WEB_ORIGINS','').split(',') if re.fullmatch(r'https://[A-Za-z0-9.-]+(?::[0-9]+)?',x.strip())}
    return origin in ORIGINS or origin in extra

@bp.before_request
def guard():
    if not enabled(): return {'error': 'Local spectator pilot disabled'}, 404
    if not origin_ok(): return {'error': 'Spectator origin not allowed'}, 403
    if request.method == 'OPTIONS': return '', 204
    if operator_enabled():
        expected='Bearer '+os.environ['PVZH_BALANCE_TOKEN']
        if hmac.compare_digest(expected.encode(),request.headers.get('Authorization','').encode()):return None
    if local_operator_enabled():
        expected = 'Bearer ' + os.environ['PVZH_SPECTATOR_TOKEN']
        supplied = request.headers.get('Authorization', '')
        if hmac.compare_digest(expected.encode(), supplied.encode()):return None
    if os.environ.get('PVZH_ANONYMOUS_LOCAL')=='1' or os.environ.get('PVZH_HOSTED_NATIVE_QUEUE')=='1':
        import anonymous_matchmaking as A
        t=A.bearer()
        mid=A.viewer(t)
        if not mid and t:
            grant=A.read(A.PREFIX+'view:'+A.hashed(t))
            target=grant and grant.get('matchId')
            if target and (request.endpoint=='spectator.matches' or (request.view_args or {}).get('match_id')==target):
                if target not in _entries:return {'error':'Spectator capture expired'},410
        if mid and (request.endpoint=='spectator.matches' or (request.view_args or {}).get('match_id')==mid):
            from flask import g
            g.pvzh_spectator_match=mid
            return None
    return {'error':'Invalid spectator credential'},403


@bp.after_request
def cors(response):
    if enabled() and origin_ok() and request.headers.get('Origin'):
        response.headers['Access-Control-Allow-Origin'] = request.headers['Origin']
        response.headers['Access-Control-Allow-Headers'] = 'Authorization'
        response.headers['Access-Control-Allow-Methods'] = 'GET, OPTIONS'
        response.headers['Vary'] = 'Origin'
    response.headers['Cache-Control'] = 'no-store'
    return response


def _prune():
    for k in list(_entries):
        if (time.monotonic() - _entries[k]['created'] > MAX_AGE or
                time.monotonic() - _entries[k].get('terminalAt',time.monotonic()) > 600):
            del _entries[k]


def retire(match_id, room):
    """Freeze the last accepted stream before deleting player state. No Redis TTL refresh."""
    with _lock:
        entry = _entries.get(match_id)
        if not entry or entry.get('retired'): return
        view = _read(entry)
        if entry['kind'] != 'web-web':
            # Drain the bounded history before removing its participants.
            for _ in range(MAX_COMMANDS // (2 * BATCH)):
                entry['cache'] = view
                next_view = _read(entry)
                if next_view.get('status') in ('fault','gone'):
                    view = next_view
                    break
                if next_view.get('total', 0) <= view.get('total', 0): break
                view = next_view
        if view.get('status') not in ('finished', 'fault', 'gone'):
            view = {**view, 'status': 'ended'}
        entry['cache'] = view
        entry['retired'] = True
        entry['retiredFull'] = bool(room.get('anonymousFull'))
        entry['retiredPublic'] = bool(room.get('anonymousPublic',entry['kind']=='web-web'))
        entry['retiredPhone'] = room.get('targetPlayerId')
        entry['terminalAt'] = time.monotonic()
        entry['cachedAt'] = time.monotonic()


def _add(key, entry):
    with _lock:
        _prune()
        if key in _entries: return
        if len(_entries) >= match_limit():
            # Retired/terminal streams must not prevent new matches being captured.
            for old in list(_entries):
                if _snapshot(_entries[old]).get('status') in ('finished','ended','gone','fault'):
                    del _entries[old]
                    break
        if len(_entries) >= match_limit(): return
        _entries[key] = {**entry, 'created': time.monotonic(), 'cachedAt': -1, 'cache': None, 'seenTotal': 0}


def track_web(room):
    if enabled() and WEB_ID.fullmatch(room):
        if os.environ.get('PVZH_CLOUD_PRODUCTION')=='1' and not operator_enabled():
            import anonymous_matchmaking as A
            if not A.policy('web-'+room):return
        _add('web-'+room, {'kind':'web-web','room':room})


def track_native(session, pid, opponent, content, initial, board, hybrid=None, *, names=None):
    if not enabled() or not NATIVE_ID.fullmatch(session or ''): return
    if os.environ.get('PVZH_CLOUD_PRODUCTION')=='1' and not operator_enabled():
        import anonymous_matchmaking as A
        allowed=A.ids('PVZH_ANONYMOUS_FULLINFO_PERSONAS')
        if hybrid:
            if not hybrid.get('anonymousFull') or hybrid.get('targetPlayerId') not in allowed:return
        elif not {pid,opponent}<=allowed:return
    import cursor_relay
    if not cursor_relay.ENABLED: return
    if hybrid:
        identity = {k:hybrid.get(k) for k in ('versionId','digest','identityKind','rulesetMode','profileId','profileLabel')}
        identity['verified'] = bool((hybrid.get('candidate') or {}).get('verified'))
        if hybrid.get('unverifiedAndroidPoolFingerprint') or hybrid.get('unverifiedAndroidPool'):
            identity['webIdentityKind'] = identity['identityKind']
            identity['identityKind'] = 'unverified-pool'
    else:
        identity = {'identityKind':'unknown','digest':None,'versionId':None,'rulesetMode':None,'verified':False}
        if content.startswith('hybrid-profile:'):
            import hybrid_versions
            profile = hybrid_versions.get(content.split(':',1)[1])
            if profile: identity.update(profile)  # registered profile, not attestation
        elif content.startswith('unverified:') and HEX.fullmatch(content.removeprefix('unverified:')):
            identity.update(identityKind='unverified-pool',digest=content.removeprefix('unverified:'))
        elif HEX.fullmatch(content):
            identity.update(identityKind='native',digest=content,verified=True)
            if os.environ.get('PVZH_CLOUD_PRODUCTION')=='1':
                import content_gate as C
                if C.ENABLED and content in C.ALLOWED:
                    identity.update(versionId='p-'+content,rulesetMode=C.HYBRID_RULESETS.get(content,'custom'))
    setup = {'initial':{k:initial[k] for k in ('entityModel','rngSeedData')},'board':board,'identity':identity}
    if len(json.dumps(setup,separators=(',',':')).encode()) > MAX_SETUP: return
    # Do not claim a complete stream if a command arrived before tracking.
    # In the normal path initialization precedes the first send, under the match lock.
    if r.exists(cursor_relay.command_key(session)):
        with _lock:
            if 'native-'+session not in _entries: return
    _add('native-'+session, {'kind':'web-native' if hybrid else 'native-native', 'room':session,
                            'participants':(pid,opponent),'setup':copy.deepcopy(setup),
                            'names':dict(names or {})})


def capture_enabled(session):
    if not enabled(): return False
    with _lock:
        _prune()
        return 'native-'+str(session) in _entries


def _read(entry):
    if entry['kind']=='web-web':
        raw=r.get('webplay:v1:'+entry['room'])
        if raw is None: return {'status':'gone','total':0,'actions':[],'setup':None}
        s=json.loads(raw)
        if set(s.get('decks',{})) != {'Plants','Zombies'}: return {'status':'waiting','total':0,'actions':[],'setup':None}
        actions=s['actions'];acks=s.get('acks',{})
        # Only show actions that BOTH clients have settled, never pending speculation.
        total=min([len(actions), *[acks.get(side,{}).get('sequence',0) for side in ('Plants','Zombies')]])
        if not 0<=total<=MAX_COMMANDS: return {'status':'fault','error':'Web history exceeded bound'}
        digest=acks.get('Plants',{}).get('digest') if acks.get('Plants')==acks.get('Zombies') else None
        status='fault' if s.get('fault') else 'finished' if s.get('finished') else 'live'
        return {'status':status,'total':total,'actions':[{'sequence':a['sequence'],'side':a['side'],'action':a['action']} for a in actions[:total]],
                'setup':{'seed':s['seed'],'decks':s['decks'],'board':s['board'],'compat':s['compat'],'versionId':s.get('spectatorVersion'),'sandbox':s.get('sandbox') is True},
                'names':{k:s.get('names',{}).get(k,k) for k in ('Plants','Zombies')},'settledDigest':digest}
    import cursor_relay
    from matchmaking import state
    session=entry['room']
    participants=[state(p) for p in entry['participants']]
    active=all(p.get('session')==session and p.get('status') in ('matched','playing') for p in participants)
    # Append bounded cursor batches to the shared worker cache; do not pull the
    # whole 40 KB Redis history again on every idle poll.
    old=entry.get('cache') or {}
    if old.get('status') in ('gone','fault'): return old
    actions=list(old.get('actions',[]))
    for _ in range(2):
        trace=cursor_relay.command_slice(session,len(actions))
        if not trace['complete'] or trace['total']>MAX_COMMANDS:return {'status':'fault','error':'Native command capture overflow or unsupported input'}
        if trace['total']<len(actions):return {'status':'gone','error':'Match history expired'}
        start=len(actions)
        actions.extend({'sequence':start+i+1,'p':p} for i,p in enumerate(trace['plays']))
        if len(actions)>=trace['total']:break
    return {'status':'live' if active or len(actions)<trace['total'] else 'ended','total':len(actions),'actions':actions,'setup':entry['setup'],'names':entry.get('names',{})}



def _snapshot(entry):
    # All viewers share one read per match per worker. Never refresh match TTL.
    with _lock:
        now=time.monotonic()
        if entry.get('retired'):return entry['cache']
        if entry['cache'] is not None and now-entry['cachedAt']<CACHE_SECONDS:return entry['cache']
        view=_read(entry)
        if view.get('total',0)<entry['seenTotal'] and view['status'] not in ('fault',):
            # A vanished stream cannot be restarted from sequence zero.
            view={'status':'gone','error':'Match history expired'}
        entry['seenTotal']=max(entry['seenTotal'],view.get('total',0))
        if view['status'] in ('gone','fault','finished','ended'):entry.setdefault('terminalAt',now)
        entry['cache']=view;entry['cachedAt']=now
        return view


def directory(allowed=None):
    with _lock:
        _prune();entries=list(_entries.items())
    rows=[]
    for key,entry in entries:
        if allowed and not allowed(key):continue
        view=_snapshot(entry)
        if view['status'] in ('gone','waiting') or not view.get('setup'):continue
        setup=view.get('setup') or {}
        rows.append({'id':key,'kind':entry['kind'],'status':view['status'],'total':view.get('total',0),'names':view.get('names',{}),
                     'versionId':setup.get('versionId') or (setup.get('identity') or {}).get('versionId')})
    return rows

def scoped_match():
    if all(os.environ.get(k)!='1' for k in ('PVZH_ANONYMOUS_LOCAL','PVZH_HOSTED_NATIVE_QUEUE')):return None
    from flask import g
    return getattr(g,'pvzh_spectator_match',None)

@bp.get('/matches')
def matches():
    mid=scoped_match()
    if mid:
        import anonymous_matchmaking as A
        if not A.policy(mid):return {'error':'Viewing permission revoked'},403
    rows=directory((lambda key:key==mid) if mid else None)
    return {'schemaVersion':1,'visibility':'authorized-full-state' if mid else 'operator-full-state','matches':[v for v in rows if not mid or v['id']==mid]}


@bp.get('/matches/<match_id>')
def stream(match_id):
    mid=scoped_match()
    if mid:
        import anonymous_matchmaking as A
        if mid!=match_id or not A.policy(mid):return {'error':'Viewing permission revoked'},403
    try:after=int(request.args.get('after','0'))
    except ValueError:return {'error':'Invalid cursor'},400
    if not 0<=after<=MAX_COMMANDS:return {'error':'Invalid cursor'},400
    with _lock:
        _prune();entry=_entries.get(match_id)
    if entry is None:return {'error':'Match not captured or expired'},404
    view=_snapshot(entry)
    if view['status']=='gone':return {'error':'Match history expired'},410
    if view['status']=='fault':return {'error':view.get('error','Match divergence; playback stopped')},409
    if after>view['total']:return {'error':'Cursor exceeds history'},409
    out={'schemaVersion':1,'visibility':'authorized-full-state' if scoped_match() else 'operator-full-state','id':match_id,'kind':entry['kind'],'status':view['status'],
         'total':view['total'],'actions':view['actions'][after:after+BATCH], 'names':view.get('names',{})}
    if request.args.get('knownSetup')!='1':out['setup']=view['setup']
    if view.get('settledDigest'):out['settledDigest']=view['settledDigest']
    return out
