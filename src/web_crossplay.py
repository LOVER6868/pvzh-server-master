"""Opt-in local development lockstep rooms. Not the native PvP wire protocol."""
import json
import hashlib
from collections import Counter
import os
import re
import secrets
import time
import unicodedata
from flask import Blueprint, request
from utils import r
from match_board import web_board, ruleset_board
import match_recorder_report as recorder

bp = Blueprint('web_crossplay', __name__, url_prefix='/webplay/v1')
SIDES = ('Plants', 'Zombies')
TTL = 3600
MAX_ACTIONS = 2048
PREFIX = 'webplay:v1:'
HEX = re.compile(r'[0-9a-f]{64}\Z')
ROOM = re.compile(r'[0-9a-f]{24}\Z')
ARITY = {'play':5,'choose':2,'chooseOffer':2,'chooseBlock':4,'selectLevel':2,
         'mulliganCard':1,'toggleMulligan':1,'replaceMulligan':1,'finishMulligan':1,'endPhase':0,'concede':1,'sandboxCommand':1}

class Fault(Exception):
    def __init__(self, message, status=400):
        super().__init__(message); self.status = status

def require(ok, message, status=400):
    if not ok: raise Fault(message, status)

def digest(x): return isinstance(x,str) and bool(HEX.fullmatch(x))
def number(x): return type(x) is int and -2147483648 <= x <= 2147483647

def display_name(value, side):
    if value is None or value == '': return side
    require(isinstance(value,str) and len(value)<=128,'Invalid display name')
    value=unicodedata.normalize('NFC',value).strip()
    require(1<=len(value)<=32 and all(not unicodedata.category(c).startswith('C') and unicodedata.category(c) not in ('Zl','Zp') for c in value),'Display name must be 1–32 printable characters')
    return value

def deck(x):
    require(isinstance(x,dict) and set(x)=={'cards','heroId','powers'}, 'Invalid deck profile')
    require(isinstance(x['cards'],list) and 4<=len(x['cards'])<=40 and all(number(v) and v>0 for v in x['cards']), 'Invalid deck cards')
    require(isinstance(x['heroId'],str) and re.fullmatch(r'[A-Za-z0-9_]{1,64}',x['heroId']), 'Invalid hero')
    require(isinstance(x['powers'],list) and len(x['powers'])==4 and len(set(map(str,x['powers'])))==4 and all(number(v) and v>0 for v in x['powers']), 'Invalid powers')
    return x

def sandbox_enabled():
    return os.environ.get('PVZH_WEB_SANDBOX','1')=='1'

def sandbox_command(c):
    require(isinstance(c,dict),'Invalid Sandbox command')
    kind=c.get('kind')
    def exact(keys): return set(c)==set(keys)
    def integer(v,lo,hi): return type(v) is int and lo<=v<=hi
    def ref(v): return isinstance(v,str) and bool(re.fullmatch(r'(?:[0-9]{1,10}|lane:[0-4]|deck:(?:Plants|Zombies):[0-9]{1,4})',v))
    def safe(v,depth=0):
        if depth>8:return False
        if v is None or type(v) is bool:return True
        if type(v) in (int,float):return abs(v)<=1000000
        if isinstance(v,str):return len(v)<=512
        if isinstance(v,list):return len(v)<=64 and all(safe(x,depth+1) for x in v)
        return isinstance(v,dict) and len(v)<=64 and all(re.fullmatch(r'[A-Za-z0-9_]{1,96}',k) and k not in ('__proto__','constructor','prototype') and safe(x,depth+1) for k,x in v.items())
    if kind=='add':
        require(exact(('kind','side','guid','count')) and c['side'] in SIDES and integer(c['guid'],1,2147483647) and integer(c['count'],1,20),'Invalid Sandbox card')
    elif kind=='resources':
        require(exact(('kind','side','amount','mode')) and c['side'] in SIDES and integer(c['amount'],-10000,10000) and c['mode'] in ('set','add'),'Invalid Sandbox resources')
    elif kind=='limit':
        require(exact(('kind','enabled')) and type(c['enabled']) is bool,'Invalid Sandbox hand limit')
    elif kind=='effect':
        require(exact(('kind','effect','data','source','targets')) and isinstance(c['effect'],str) and bool(re.fullmatch(r'[A-Za-z][A-Za-z0-9_]{0,95}EffectDescriptor',c['effect'])) and isinstance(c['data'],dict) and safe(c['data']) and len(json.dumps(c['data'],separators=(',',':'),ensure_ascii=False))<=4096 and ref(c['source']) and isinstance(c['targets'],list) and 1<=len(c['targets'])<=20 and all(ref(v) for v in c['targets']),'Invalid Sandbox effect')
    else:raise Fault('Unknown Sandbox command')
    return c

def action(x, side, sandbox=False):
    require(isinstance(x,dict) and set(x)=={'method','args'},'Invalid action')
    m,a=x['method'],x['args']
    require(isinstance(m,str) and m in ARITY and isinstance(a,list) and len(a)==ARITY[m],'Unsupported action')
    if m=='sandboxCommand':
        require(sandbox and sandbox_enabled(),'Sandbox is not enabled for this room',403);sandbox_command(a[0])
    elif m in ('replaceMulligan','finishMulligan','concede'):
        require(a==[side],'Wrong player',403)
    elif m=='chooseBlock':
        require(type(a[0]) is bool and all(v is None or number(v) for v in a[1:]),'Invalid block action')
    else:
        require(all(v is None or number(v) for v in a),'Invalid action arguments')
        if a: require(number(a[0]),'Missing action identity')
    return x

def origin_ok():
    return request.headers.get('Origin') in os.environ.get('PVZH_WEBPLAY_ORIGINS','http://127.0.0.1:8765,http://localhost:8765').split(',')

def hosted_queue_enabled():
    return (os.environ.get('PVZH_CLOUD_PRODUCTION')=='1' and
            os.environ.get('PVZH_HOSTED_WEB_QUEUE')=='1' and
            os.environ.get('PVZH_WEBPLAY_ENABLED')!='1')

# Production permits only token-scoped gameplay of broker-created rooms.
HOSTED_ROOM_ENDPOINTS = {'web_crossplay.'+name for name in ('poll','ack','submit','fault','leave')}

@bp.before_request
def guard():
    if not origin_ok(): return {'error':'Origin not allowed'},403
    if request.method=='OPTIONS': return '',204
    if os.environ.get('PVZH_CLOUD_PRODUCTION')=='1':
        if not hosted_queue_enabled() or getattr(request,'endpoint',None) not in HOSTED_ROOM_ENDPOINTS:
            return {'error':'Hosted Web queue room access only; direct rooms disabled'},404
    elif os.environ.get('PVZH_WEBPLAY_ENABLED')!='1':
        return {'error':'Local webplay disabled'},404
    if request.method=='POST' and (request.content_length is None or request.content_length>16384): return {'error':'Request too large'},413

@bp.after_request
def cors(response):
    if origin_ok():
        response.headers['Access-Control-Allow-Origin']=request.headers['Origin']
        response.headers['Vary']='Origin'
        response.headers['Access-Control-Allow-Methods']='POST, GET, OPTIONS'
        response.headers['Access-Control-Allow-Headers']='Content-Type, Authorization'
    response.headers['Cache-Control']='no-store'
    return response

@bp.errorhandler(Fault)
def failed(exc): return {'error':str(exc)},exc.status

def body():
    x=request.get_json(silent=True); require(isinstance(x,dict),'Expected JSON object'); return x

def compatible(x):
    require(digest(x.get('catalog')) and digest(x.get('engine')),'Missing compatibility fingerprint')
    version=x.get('versionId');require(version is None or isinstance(version,str) and re.fullmatch(r'(?:stock|custom|[pv]-[0-9a-f]{64})',version),'Invalid version')
    return {'catalog':x['catalog'],'engine':x['engine'],**({'versionId':version} if version is not None else {})}

def auto_record_balance():
    import balance_recording
    return os.environ.get('PVZH_AUTO_RECORD_BALANCE')=='1' and balance_recording.accepting()

def balance_available():
    return ((os.environ.get('PVZH_AUTO_RECORD_BALANCE')=='1' or os.environ.get('PVZH_WEBPLAY_BALANCE_ENABLED')=='1') and
            os.environ.get('PVZH_BALANCE_DURABLE')=='1' and bool(os.environ.get('PVZH_BALANCE_TOKEN')))

def canonical(x): return json.dumps(x, sort_keys=True, separators=(',', ':'), ensure_ascii=True)

def web_record(room,s,val):
    ruleset=hashlib.sha256(canonical({'source':'server_webplay','compat':s['compat'],'board':ruleset_board(s['board'])}).encode()).hexdigest()
    record={'schemaVersion':1,'matchId':hashlib.sha256(('webplay:v1:'+room).encode()).hexdigest()[:32],
            'source':'server_webplay','matchType':'web_test','rulesetId':ruleset,'startedAt':s['startedAt'],
            'finishedAt':s['finishedAt'],'winner':val['winner'],'winnerConfidence':'matched_web_clients',
            'completionReason':'web_lockstep_completion','webCompatibility':s['compat'],'webBoard':s['board'],
            'players':[{'faction':side,'heroId':s['decks'][side]['heroId'],'displayName':s['names'][side],
                        'deck':dict(Counter(map(str,s['decks'][side]['cards']))),
                        'superpowers':dict(Counter(map(str,s['decks'][side]['powers'])))} for side in SIDES],
            'webActionCount':len(s['actions']),'settledDigest':val['digest'],'versionId':s.get('spectatorVersion'),'anonymous':bool(s.get('anonymous'))}
    if s['actions'] and s['actions'][-1]['action']['method']=='concede':
        record['concededBy']=s['actions'][-1]['side'];record['completionReason']='client_concession'
    # Do not expose authentication/nonces or confuse web commands with native protobuf captures.
    record['webReplay']={'version':1,'seed':s['seed'],'decks':s['decks'],
                         'actions':[{k:a[k] for k in ('sequence','side','action')} for a in s['actions']]}
    record['webReplayComplete']=True
    if len(canonical(record).encode())>56*1024:
        record.pop('webReplay');record['webReplayComplete']=False
    if recorder.enabled():
        record['matchRecorder']=recorder.metadata(web=True)
        recorder.fit(record,56*1024)
    return record

def publish_balance(key,s):
    if s.get('sandbox') or not s.get('balance') or not s.get('finished') or s.get('fault') or s.get('balanceStatus')=='saved':return
    if s.get('balanceDecision') is False:return
    if 'balanceDecision' not in s:
        import balance_recording
        try:policy=balance_recording.status()
        except Exception:return
        if not policy['paused'] and s['startedAt']>=policy['cutoff'] or s.get('finishedAt',0)<=policy['changedAt']:
            s['balanceDecision']=True
        else:
            s['balanceDecision']=False;s['balance']=False;s['balanceStatus']='recording paused — not saved';save(key,s);return
    if not balance_available():s['balanceStatus']='unavailable';save(key,s);return
    try:
        from balance_outbox import publish_web_record
        record=web_record(key.removeprefix(PREFIX),s,s['acks']['Plants'])
        s['balanceStatus']='saved' if publish_web_record(record) else 'outbox full — retrying'
    except Exception:
        s['balanceStatus']='pending — storage unavailable'
    save(key,s)
    if s['balanceStatus']=='saved':audit('balance_saved',key,s,matchId=record['matchId'])

def side_token(): return secrets.token_urlsafe(32)
def audit(event,key,s,**fields):
    # Accepted events only, no auth tokens, invites, headers or polling spam.
    print('[WEBPLAY] '+json.dumps({'event':event,'room':key.removeprefix(PREFIX),'sequence':len(s['actions']),**fields},ensure_ascii=True,separators=(',',':')),flush=True)

def save(key,s): r.set(key,json.dumps(s,separators=(',',':')),ex=(600 if s.get('finished') else 180) if s.get('anonymous') else TTL)
def auth(s):
    header=request.headers.get('Authorization','')
    require(header.startswith('Bearer '),'Invalid player token',403)
    token=header.removeprefix('Bearer ')
    for side,v in s['tokens'].items():
        if secrets.compare_digest(token.encode(),v.encode()): return side
    raise Fault('Invalid player token',403)

def retire_room(key,s):
    try:
        import spectator
        spectator.retire('web-'+key.removeprefix(PREFIX),s)
    except Exception:
        pass  # observation cannot prevent cleanup
    r.delete(key)


def with_room(room, callback):
    require(bool(ROOM.fullmatch(room)),'Invalid room',404)
    key=PREFIX+room
    with r.lock(key+':lock',timeout=10,blocking_timeout=2):
        raw=r.get(key); require(raw is not None,'Room missing or expired',404)
        s=json.loads(raw)
        if os.environ.get('PVZH_CLOUD_PRODUCTION')=='1':
            require(s.get('anonymous') and s.get('hostedWeb') is True,'Hosted Web room unavailable',404)
            auth(s)  # even terminal rooms require the assigned player credential
        if s.get('anonymous') and not s.get('finished'):
            side=auth(s);now=time.time()
            if not all(now-v<180 for v in s['lastSeen'].values()):
                retire_room(key,s)
                raise Fault('Match participant expired',410)
            if now-s['lastSeen'][side]>=15:
                s['lastSeen'][side]=now;save(key,s)
        return callback(key,s)

def status(s):
    return 'diverged' if s['fault'] else 'waiting' if len(s['tokens'])<2 else 'finished' if s.get('finished') else 'ready' if ready(s) else 'syncing'

def ready(s):
    a=s['acks']; n=len(s['actions'])
    return len(s['tokens'])==2 and len(a)==2 and all(v['sequence']==n for v in a.values()) and a['Plants']['digest']==a['Zombies']['digest'] and not s['fault']

@bp.post('/rooms')
def create():
    x=body(); side=x.get('side'); require(side in SIDES,'Invalid faction'); comp=compatible(x); profile=deck(x.get('deck'))
    room=secrets.token_hex(12); invite=side_token(); token=side_token()
    opt=x.get('balance',False); require(type(opt) is bool,'Invalid Balance option'); opt=opt or auto_record_balance(); import balance_recording; opt=opt and balance_recording.accepting(); require(not opt or balance_available(),'Web Balance requires the local durable Balance service',409)
    version=x.get('versionId')
    if version is not None and (not isinstance(version,str) or not re.fullmatch(r'(?:stock|custom|[pv]-[0-9a-f]{64})',version)):version=None
    s={'spectatorVersion':version,'balance':opt,'balanceStatus':'waiting' if opt else 'disabled','startedAt':time.time(),'compat':comp,'seed':str(secrets.randbits(32)),'board':web_board(room),'invite':invite,'tokens':{side:token},'decks':{side:profile},'names':{side:display_name(x.get('name'),side)},'actions':[],'acks':{},'fault':None,'finished':False}
    with r.lock(PREFIX+'create-lock',timeout=10,blocking_timeout=2):
        import cloud_resources
        cap=cloud_resources.config()['webRooms'] if cloud_resources.enabled() else 16
        require(sum(1 for k in r.scan_iter(match=PREFIX+'*') if ROOM.fullmatch(k.decode().removeprefix(PREFIX)))<cap,'Web room limit reached',429)
        pressure=cloud_resources.admission(optional=True)
        require(not pressure,pressure or '',503)
        save(PREFIX+room,s)
        audit("create",PREFIX+room,s,side=side,name=s["names"][side],seed=s["seed"],board=s["board"],deck=profile)
    return {'room':room,'invite':invite,'token':token,'side':side,'balance':opt},201

@bp.post('/rooms/<room>/join')
def join(room):
    x=body(); comp=compatible(x); profile=deck(x.get('deck'))
    def run(key,s):
        require(len(s['tokens'])==1,'Room already full',409)
        require(isinstance(x.get('invite'),str) and secrets.compare_digest(x['invite'].encode(),s['invite'].encode()),'Invalid invitation',403)
        require(comp==s['compat'],'Catalog or engine mismatch',409)
        side=next(v for v in SIDES if v not in s['tokens']); require(x.get('side')==side,'Choose '+side,409)
        require(not s.get('balance') or os.environ.get('PVZH_AUTO_RECORD_BALANCE')=='1' or x.get('balance') is True,'Host enabled Balance recording; tick the Balance checkbox to consent',409)
        name=display_name(x.get('name'),side); token=side_token(); s['tokens'][side]=token;s['decks'][side]=profile;s.setdefault('names',{})[side]=name;s['invite']='';save(key,s);audit('join',key,s,side=side,name=name,deck=profile)
        try:
            import spectator
            spectator.track_web(room)
        except Exception:
            pass
        return {'room':room,'token':token,'side':side,'balance':s.get('balance',False)}
    return with_room(room,run)

@bp.get('/rooms/<room>')
def poll(room):
    def run(key,s):
        side=auth(s)
        publish_balance(key,s)
        require(s.get('board') is not None,'Room predates board configuration update; create a new room',409)
        try: after=int(request.args.get('after','0'))
        except ValueError: raise Fault('Invalid cursor')
        require(0<=after<=len(s['actions']),'Invalid cursor',409)
        out={'side':side,'sequence':len(s['actions']),
                'balance':s.get('balance',False),'balanceStatus':s.get('balanceStatus','disabled'),'names':{k:s.get('names',{}).get(k,k) for k in s['tokens']},'actions':s['actions'][after:after+32],'status':status(s),'fault':s['fault'],'acks':s['acks']}
        if request.args.get('knownSetup')!='1':
            out.update(seed=s['seed'],board=s.get('board'),decks=s['decks'] if len(s['tokens'])==2 else None,sandbox=s.get('sandbox') is True)
        return out
    return with_room(room,run)

@bp.post('/rooms/<room>/ack')
def ack(room):
    x=body()
    def run(key,s):
        side=auth(s); require(len(s['tokens'])==2,'Waiting for opponent',409)
        require(type(x.get('sequence')) is int and x['sequence']==len(s['actions']),'Stale acknowledgement',409)
        require(digest(x.get('digest')) and type(x.get('finished')) is bool,'Invalid acknowledgement')
        require('owner' in x and x.get('owner') in (*SIDES,None) and isinstance(x.get('mulligan'),list) and all(v in SIDES for v in x['mulligan']) and len(x['mulligan'])<=2 and len(set(x['mulligan']))==len(x['mulligan']),'Invalid turn authority')
        winner=x.get('winner')
        require(winner in (*SIDES,'Draw',None) and (winner is None or x['finished']), 'Invalid winner')
        require(not s.get('balance') or not x['finished'] or winner in (*SIDES,'Draw'),'Missing Balance winner')
        if s.get('balance') and x['finished'] and s['actions'] and s['actions'][-1]['action']['method']=='concede':
            require(winner!=s['actions'][-1]['side'] and winner in SIDES,'Concession winner mismatch')
        old=s['acks'].get(side)
        val={'sequence':x['sequence'],'digest':x['digest'],'finished':x['finished'],'owner':x['owner'],'mulligan':x['mulligan'],'winner':winner}
        if old and old['sequence']==val['sequence']: require(old==val,'Conflicting acknowledgement',409)
        s['acks'][side]=val
        if all(v['sequence']==len(s['actions']) for v in s['acks'].values()) and len(s['acks'])==2:
            if s['acks']['Plants']!=s['acks']['Zombies']:
                if not s['fault']: audit('divergence',key,s,acks=s['acks'])
                s['fault']='State mismatch at sequence '+str(x['sequence'])
            elif val['finished'] and not s['finished']:
                s['finished']=True; s['finishedAt']=time.time(); import balance_recording
                try:
                    policy=balance_recording.status()
                    s['balanceDecision']=not policy['paused'] and s['startedAt']>=policy['cutoff']
                except Exception:
                    # Leave the decision pending if policy storage is unavailable.
                    pass
                if s.get('balance') and s.get('balanceDecision') is False:s['balance']=False;s['balanceStatus']='recording paused — not saved'
                audit('finished',key,s,digest=val['digest'])
            elif not old or old['sequence']!=val['sequence']: audit('settled',key,s,digest=val['digest'],owner=val['owner'])
        save(key,s);publish_balance(key,s);return {'status':status(s),'fault':s['fault'],'balanceStatus':s.get('balanceStatus','disabled')}
    return with_room(room,run)

@bp.post('/rooms/<room>/actions')
def submit(room):
    x=body()
    def run(key,s):
        side=auth(s); cmd=action(x.get('action'),side,s.get('sandbox') is True); nonce=x.get('nonce')
        require(isinstance(nonce,str) and re.fullmatch(r'[0-9a-f]{32}',nonce),'Invalid action nonce')
        for old in reversed(s['actions']):
            if old['side']==side and old['nonce']==nonce:
                require(old['action']==cmd,'Nonce reused',409);return old
        require(status(s)=='ready','Room not ready',409)
        authority=s['acks'][side]
        method=cmd['method']
        require(method=='concede' or (side in authority['mulligan'] and method in ('mulliganCard','toggleMulligan','replaceMulligan','finishMulligan')) or (authority['owner']==side and method not in ('mulliganCard','toggleMulligan','replaceMulligan','finishMulligan')),'Not your action',403)
        require(type(x.get('after')) is int and x['after']==len(s['actions']),'Stale action cursor',409)
        require(len(s['actions'])<MAX_ACTIONS,'Room action limit reached',409)
        row={'sequence':len(s['actions'])+1,'side':side,'nonce':nonce,'action':cmd};s['actions'].append(row);save(key,s);audit('play',key,s,side=side,action=cmd);return row,201
    return with_room(room,run)

@bp.post('/rooms/<room>/fault')
def fault(room):
    x=body()
    def run(key,s):
        auth(s); require(type(x.get('sequence')) is int and 0<=x['sequence']<=len(s['actions']),'Invalid fault cursor')
        if not s['fault']: audit('fault',key,s,at=x['sequence'])
        s['fault']=s['fault'] or ('Client rejected action at sequence '+str(x['sequence'])); save(key,s);return {'status':status(s)}
    return with_room(room,run)

@bp.post('/rooms/<room>/leave')
def leave(room):
    def run(key,s):
        side=auth(s); publish_balance(key,s); require(not (s.get('finished') and s.get('balance') and s.get('balanceStatus')!='saved'),'Balance record pending; sync/download the outbox and retry leaving',409); audit('leave',key,s,side=side,status=status(s)); retire_room(key,s); return {'status':'closed'}
    return with_room(room,run)
