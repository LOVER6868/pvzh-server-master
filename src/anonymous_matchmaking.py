"""Anonymous, loopback-only matchmaking pilot. No accounts or persistent identities.
All reservations share the native matchmaking lock; pair commits use Redis MULTI.
The existing native protocol is retained (Casual, not client Challenge mode).
"""
import hashlib, hmac, json, os, re, secrets, time
from flask import Blueprint, request
from utils import r
from display_names import native_display_name
import web_crossplay as W
import hybrid_local as H
import hybrid_versions as V
import matchmaking as M
import cloud_resources as C
import content_gate

bp = Blueprint('anonymous_matchmaking', __name__, url_prefix='/multiplayer/v1')
PREFIX='anonymous:v1:'
INDEX=PREFIX+'tickets'
WAIT=90; JOIN=120; VIEW=7200; MAX_TICKETS=32; MAX_GRANTS=32
INVITE_TTL=1800; MAX_INVITES=32
INVITE_CODE=re.compile(r'[0-9A-F]{20}\Z')
TOKEN=re.compile(r'[A-Za-z0-9_-]{32,256}\Z')
MATCH=re.compile(r'(?:web-[a-f0-9]{24}|native-[a-f0-9]{32})\Z')
VERSION=re.compile(r'(?:stock|custom|[pv]-[a-f0-9]{64})\Z')

def enabled():
    if not H.coexist() or os.environ.get('PVZH_CURSOR_RELAY')!='1':
        return False
    if os.environ.get('PVZH_CLOUD_PRODUCTION')=='1':
        return os.environ.get('PVZH_HOSTED_NATIVE_QUEUE')=='1' and H.enabled() and C.enabled() and not C.production_issues()
    return os.environ.get('PVZH_ANONYMOUS_LOCAL')=='1'
def hosted_spectator():return os.environ.get('PVZH_HOSTED_SPECTATOR','1')=='1'
def hosted_bots(opponent='native'):
    return os.environ.get('PVZH_HOSTED_BOTS','1' if opponent=='web' else '0')=='1'
def hosted_ticket_allowed(t):
    return bool(t.get('hosted') and not t.get('manual') and (not t.get('bot') or hosted_bots(t.get('opponent'))) and (not t.get('full') or hosted_spectator()))
def ids(name):return {x.strip() for x in os.environ.get(name,'').split(',') if H.ID.fullmatch(x.strip())}
def token():return secrets.token_urlsafe(32)
def hashed(t):return hashlib.sha256(t.encode('ascii')).hexdigest()
def bearer():
    h=request.headers.get('Authorization','');t=h[7:] if h.startswith('Bearer ') else ''
    return t if TOKEN.fullmatch(t) else None
def read(k):
    v=r.get(k);return json.loads(v) if v else None
def write(k,v,ttl,db=r):db.set(k,json.dumps(v,separators=(',',':')),ex=ttl)
def lock():return r.lock(M.LOCK_NAME,timeout=15,blocking_timeout=2)
def require(ok,msg,status=400):W.require(ok,msg,status)

def tickets():
    keys=read(INDEX) or []
    return [(k,v) for k in keys if (v:=read(k)) is not None]
def ticket():
    t=bearer();require(t,'Invalid queue credential',403)
    k=PREFIX+'ticket:'+hashed(t);v=read(k);require(v is not None,'Queue expired',410);return k,v

def profile(x):
    side=x.get('side');opp=x.get('opponent');require(side in W.SIDES and opp in ('web','native','either'),'Invalid queue preference')
    comp=x.get('compat');require(isinstance(comp,dict),'Missing compatibility');compat=W.compatible(comp)
    version=comp.get('versionId');require(version is None or isinstance(version,str) and VERSION.fullmatch(version),'Invalid version')
    deck=W.deck(x.get('deck'));name=W.display_name(x.get('name'),side)
    manual=x.get('manualCompatibility',False);full=x.get('allowFullInformation',False);target=x.get('targetPlayerId')
    record=x.get('recordBalance',False);bot=x.get('bot',False);sandbox=x.get('sandbox',False)
    require(type(sandbox) is bool,'Invalid Sandbox option')
    require(not sandbox or (W.sandbox_enabled() and opp=='web' and not bot and not record),'Sandbox requires Web-only opt-in without Balance or bots',403)
    require(all(type(v) is bool for v in (manual,full,record,bot)),'Invalid queue flags')
    visibility=x.get('watchVisibility','public')
    require(isinstance(visibility,str) and visibility in ('public','invite'),'Invalid spectator visibility')
    require(not bot or opp in ('web','native'),'Select Web only or Android only for bot play')
    import balance_recording
    record=not sandbox and balance_recording.accepting() and (record or W.auto_record_balance())
    require(not record or W.balance_available(),'Balance recording is unavailable',409)
    require(target is None or opp=='native' and isinstance(target,str) and H.ID.fullmatch(target),'Invalid reserved persona')
    require(not manual or (opp=='native' and target and H.allow_unattested() and target in ids('PVZH_ANONYMOUS_MANUAL_PERSONAS')),'Manual testing requires operator-authorized reserved persona',403)
    unverified_pool = x.get('allowUnverifiedAndroid', False)
    require(type(unverified_pool) is bool, 'Invalid unverified Android preference')
    require(not unverified_pool or (opp != 'web' and not manual and target is None),
            'Unverified Android pool requires open Android matchmaking')
    native=x.get('nativeIdentity');registered=None
    if opp!='web':
        require(isinstance(native,dict),'Native identity required')
        try:
            p=V.profile({**native,'label':'Queue validation'});registered=V.get(p['profileId'])
            H.safe_deck({**deck,'side':side,'name':name,'heroAssetId':native.get('heroAssetId')})
        except (ValueError,TypeError):raise W.Fault('Invalid native profile or deck')
        require(p['identityKind']=='native' or manual or unverified_pool,'Native fingerprint required',403)
        if unverified_pool and p['identityKind']=='catalog':
            registered=registered or p
        require(registered is not None,'Native profile not registered by operator',409)
        require(version is None or version==p['versionId'],'Version mismatch',409)
        if unverified_pool:
            require(bool(content_gate.UNVERIFIED_CARD_DATA), 'Unverified Android pool is disabled', 409)
        require(p['identityKind']!='catalog' or compat['catalog']==p['digest'],'Catalog profile mismatch',409)
    else:require(not manual and target is None,'Invalid Web-only options');native=None
    if os.environ.get('PVZH_CLOUD_PRODUCTION')=='1':
        require(not manual,'Hosted manual compatibility disabled',403)
        require(not bot or hosted_bots(opp),'Hosted bots disabled',403)
        require(not full or hosted_spectator(),'Hosted full-information spectating disabled',403)
        if not W.hosted_queue_enabled():
            require(opp!='web','Hosted Web queue disabled',503)
            opp='native'
    else:
        require(opp=='native' or os.environ.get('PVZH_WEBPLAY_ENABLED')=='1','Webplay disabled',503)
    require(opp=='web' or H.enabled(),'Hybrid disabled',503)
    return {'side':side,'opponent':opp,'compat':compat,'versionId':version,'deck':deck,'name':name,'native':native,'profile':registered,'target':target,'allowUnverifiedAndroid':unverified_pool,'manual':manual,'full':full,'watchVisibility':visibility,'recordBalance':record,'sandbox':sandbox,'bot':bot,'hosted':os.environ.get('PVZH_CLOUD_PRODUCTION')=='1','status':'waiting','created':time.time()}

def rate(kind,limit):
    # Local pilot: shared bounded counter; never trust forwarded IP headers.
    k=PREFIX+'rate:'+kind+':'+str(int(time.time()//60))
    n=r.incr(k);r.expire(k,70);require(n<=limit,'Too many requests; retry shortly',429)

def capacity_web():
    cap=C.config()['webRooms'] if C.enabled() else 16
    return sum(1 for k in r.scan_iter(match=W.PREFIX+'*') if W.ROOM.fullmatch(M.txt(k).removeprefix(W.PREFIX)))<cap

def assign(t,kind,rid,pt,record=False):
    return {**t,'status':'matched','assignment':{'kind':kind,'side':t['side'],'room':rid,'matchId':('web-' if kind=='web-web' else 'native-')+rid,'playerToken':pt,'recordBalance':record,'sandbox':bool(t.get('sandbox')),'bot':bool(t.get('bot'))}}

def pair_web(k,t,entries):
    if t['opponent']=='native':return False
    hosted=os.environ.get('PVZH_CLOUD_PRODUCTION')=='1'
    if hosted and not W.hosted_queue_enabled():return False
    for pk,p in entries:
        if pk==k or p['status']!='waiting' or p['opponent']=='native' or t['side']==p['side'] or t['compat']!=p['compat'] or t['versionId']!=p['versionId'] or bool(t.get('sandbox'))!=bool(p.get('sandbox')):continue
        if hosted and any(not hosted_ticket_allowed(v) for v in (t,p)):continue
        with r.lock(W.PREFIX+'create-lock',timeout=10,blocking_timeout=2):
            if not capacity_web() or (hosted and C.admission()):return False
            rid=secrets.token_hex(12);players=[t,p];tokens={v['side']:token() for v in players}
            import balance_recording
            sandbox=bool(t.get('sandbox'));record=not sandbox and balance_recording.accepting() and W.balance_available() and (W.auto_record_balance() or all(v.get('recordBalance',False) for v in players))
            s={'spectatorVersion':t['versionId'],'sandbox':sandbox,'balance':record,'balanceStatus':'waiting' if record else 'disabled','startedAt':time.time(),'compat':t['compat'],'seed':str(secrets.randbits(32)),'board':W.web_board(rid),'invite':'','tokens':tokens,'decks':{v['side']:v['deck'] for v in players},'names':{v['side']:v['name'] for v in players},'actions':[],'acks':{},'fault':None,'finished':False,'anonymous':True,'hostedWeb':hosted,'anonymousFull':(not hosted or hosted_spectator()) and all(v['full'] for v in players),'anonymousPublic':all(v.get('watchVisibility','public')=='public' for v in players),'lastSeen':{v['side']:time.time() for v in players}}
            with r.pipeline() as pipe:
                write(W.PREFIX+rid,s,JOIN,pipe)
                for key,v in ((k,t),(pk,p)):write(key,assign(v,'web-web',rid,tokens[v['side']],record),JOIN,pipe)
                pipe.execute()
            import spectator
            spectator.track_web(rid)
            return True
    return False

def spectator_request():
    return getattr(request,'endpoint','') in {'anonymous_matchmaking.'+x for x in ('matches','watch','watch_invite','issue_invite','revoke_invite')}

def origin_ok():
    if W.origin_ok():return True
    if not spectator_request():return False
    import spectator
    return spectator.origin_ok()

def cors(response):
    if origin_ok() and request.headers.get('Origin'):
        response.headers['Access-Control-Allow-Origin']=request.headers['Origin']
        response.headers['Vary']='Origin'
        response.headers['Access-Control-Allow-Methods']='GET, POST, OPTIONS'
        response.headers['Access-Control-Allow-Headers']='Content-Type, Authorization'
    response.headers['Cache-Control']='no-store'
    return response

@bp.before_request
def guard():
    if not origin_ok():return {'error':'Origin not allowed'},403
    if request.method=='OPTIONS':return '',204
    if not enabled():return {'error':'Anonymous local matchmaking disabled'},404
    if request.method=='POST' and (request.content_length is None or request.content_length>16384):return {'error':'Request too large'},413
bp.after_request(cors)
@bp.errorhandler(W.Fault)
def failure(e):return {'error':str(e)},e.status

@bp.post('/queue')
def queue():
    rate('queue',60);t=profile(W.body())
    with lock():
        reap_due();pressure=C.admission();require(not pressure,pressure or '',503)
        entries=tickets();require(len(entries)<MAX_TICKETS,'Queue capacity reached',429)
        raw=token();k=PREFIX+'ticket:'+hashed(raw)
        with r.pipeline() as pipe:
            write(k,t,WAIT,pipe);write(INDEX,[a for a,_ in entries]+[k],900,pipe);pipe.execute()
        pair_web(k,t,entries)
    return {'queueToken':raw},201

@bp.get('/status')
def status():
    with lock():
        k,t=ticket()
        if t['status']=='waiting':
            reap_due()
            r.expire(k,WAIT);pair_web(k,t,tickets());t=read(k)
        if t['status']=='matched':
            a=t['assignment'];s=read(W.PREFIX+a['room']) if a['kind']=='web-web' else H.room(a['room'])
            if not s:return {'status':'expired'}
            if a['kind']=='web-native' and (M.state(s['web']).get('session')!=s['id'] or M.state(s['targetPlayerId']).get('session')!=s['id']):return {'status':'expired'}
            return {'status':'matched','assignment':a}
        return {'status':t['status']}

@bp.post('/cancel')
def cancel():
    with lock():
        k,t=ticket()
        # Once paired, use the ordinary leave path. Returning 409 makes the
        # current client adopt the stable assignment instead of orphaning it.
        require(t['status']!='matched','Already matched; leave the assigned match',409)
        write(k,{'status':'cancelled'},30)
    return {'status':'cancelled'}

def virtual(pid):
    return bool(pid and isinstance(pid,str) and H.ID.fullmatch(pid) and r.exists(PREFIX+'virtual:'+pid))

def close_native(s):
    # Called under matchmaking lock. Only remove this exact room's sessions.
    try:
        import spectator
        spectator.retire('native-'+s['id'],s)
    except Exception:
        pass
    for pid in (s['web'],s['targetPlayerId']):
        if M.state(pid).get('session')==s['id']:M.cleanup_session(pid)
        if M.txt(r.get(H.persona_key(pid)))==s['id']:r.delete(H.persona_key(pid))
    r.delete(H.room_key(s['id']));H.index_rooms([rid for rid in H.room_ids() if rid!=s['id']])

def reap_web():
    # Bound work by the existing room limit and hold the room lock while rechecking.
    now=time.time()
    for raw in r.scan_iter(match=W.PREFIX+'*'):
        key=M.txt(raw)
        if not W.ROOM.fullmatch(key.removeprefix(W.PREFIX)):continue
        s=read(key)
        if not s or not s.get('anonymous') or s.get('finished') or not any(now-v>=180 for v in s.get('lastSeen',{}).values()):continue
        with r.lock(key+':lock',timeout=10,blocking_timeout=2):
            s=read(key)
            if s and s.get('anonymous') and not s.get('finished') and any(time.time()-v>=180 for v in s.get('lastSeen',{}).values()):W.retire_room(key,s)


def reap_native():
    # Only anonymous rooms; leave legacy operator rooms and Balance data alone.
    if not enabled():return
    for s in H.all_rooms():
        if s.get('anonymous') and not s.get('nativeCompleted') and any(M.state(p).get('session')!=s['id'] for p in (s['web'],s['targetPlayerId'])):
            close_native(s)


_last_reap=-float('inf')
def reap_due():
    global _last_reap
    now=time.monotonic()
    if now-_last_reap<15:return
    reap_native();reap_web();_last_reap=now


def retire_native(pid):
    # A new Casual search may release an expired/completed anonymous room,
    # but must never take over an active match or a legacy operator room.
    if not enabled():return
    s=H.room_for_phone(pid)
    if not s or not s.get('anonymous') or s['targetPlayerId']!=pid:return
    with lock():
        s=H.room_for_phone(pid)
        if not s or not s.get('anonymous') or s['targetPlayerId']!=pid:return
        if s.get('nativeCompleted') or any(M.state(p).get('session')!=s['id'] for p in (pid,s['web'])):close_native(s)

def scoped_hybrid(s,t):
    return bool(enabled() and s and s.get('anonymous') and t and hmac.compare_digest(s.get('anonymousTokenHash',''),hashed(t)))

def pair_native(pid,side,sd):
    """Called before native queue processing. None means normal native fallback."""
    if not enabled() or not H.enabled() or not H.ID.fullmatch(pid or ''):return None
    from version_routes import selected
    route=selected();reported=request.headers.get('X-PvZH-Content-SHA256','')
    try:
        x=json.loads(sd);d=x['Deck'];main=d['main'];powers=d['super']
        if not isinstance(main,dict) or not isinstance(powers,dict) or any(type(v)!=int or not 1<=v<=4 for v in main.values()) or any(type(v)!=int or v!=1 for v in powers.values()) or sum(main.values())!=40 or len(powers)!=4 or not all(str(k).isdecimal() and 0<int(k)<2**31 for k in [*main,*powers]) or x['Faction']!=side or not isinstance(x.get('HeroAssetId'),str) or not x['HeroAssetId']:return None
        if len(sd.encode())>16384:return None
    except (ValueError,KeyError,TypeError):return None
    with lock():
        old=M.state(pid)
        if old and (old.get('status')!='waiting' or old.get('faction')!=side or not M.recently_seen(old,M.WAIT_TTL)):return None
        if H.room_for_phone(pid) or virtual(pid) or r.exists(M.friendly_intent(pid)):return None
        rooms=H.all_rooms()
        for stale in rooms:
            if stale.get('anonymous') and not stale.get('nativeCompleted') and any(M.state(p).get('session')!=stale['id'] for p in (stale['web'],stale['targetPlayerId'])):close_native(stale)
        rooms=H.all_rooms();cap=C.config()['hybridRooms'] if C.enabled() else H.MAX_ROOMS
        if len(rooms)>=cap or r.get(H.KEY) or C.admission():return None
        for k,t in tickets():
            if t['status']!='waiting' or t['opponent']=='web' or t['side']==side or t['target'] not in (None,pid):continue
            if os.environ.get('PVZH_CLOUD_PRODUCTION')=='1' and not hosted_ticket_allowed(t):continue
            p=t['profile'];n=t['native']
            if not p:continue
            pool_catalog = t.get('allowUnverifiedAndroid') and p['identityKind']=='catalog'
            if (not pool_catalog and V.get(p['profileId'])!=p) or (route and route['profileId']!=p['profileId']):continue
            verified=p['identityKind']=='native' and reported==p['digest']
            if reported and not verified:continue
            unverified_pool = (content_gate.UNVERIFIED_CARD_DATA if t.get('allowUnverifiedAndroid')
                               and not route and not reported else None)
            if not verified and not unverified_pool and not (t['manual'] and pid==t['target'] and pid in ids('PVZH_ANONYMOUS_MANUAL_PERSONAS') and H.allow_unattested()):continue
            web=str(secrets.randbelow(10**15)+10**15)
            if web==pid or M.state(web) or H.room_for_phone(web) or virtual(web):continue
            rid=secrets.token_hex(16);pt=token();now=time.time();deck=H.safe_deck({**t['deck'],'side':t['side'],'name':t['name'],'heroAssetId':n['heroAssetId']});sel=H.selection_for(web,deck)
            s={'id':rid,'status':'paired','side':t['side'],'digest':p['digest'],'versionId':p['versionId'],'identityKind':p['identityKind'],'manualCompatibility':t['manual'],'rulesetMode':p['rulesetMode'],'web':web,'selection':sel,'candidate':{'pid':pid,'side':side,'sd':sd,'name':native_display_name(x) or side,'verified':verified,'seen':now},'sendId':0,'lastSend':None,'profileId':p['profileId'],'profileLabel':p['label'],'targetPlayerId':pid,'recordBalance':bool(__import__('balance_recording').accepting() and W.balance_available() and (W.auto_record_balance() or (t.get('recordBalance') and pid in ids('PVZH_ANONYMOUS_BALANCE_PERSONAS')))),'bot':bool(t.get('bot')),'practice':False,'practiceSetup':None,'practiceTerrain':None,'anonymous':True,'unverifiedAndroidPoolFingerprint':unverified_pool,'anonymousTokenHash':hashed(pt),'anonymousFull':bool(t['full'] and pid in ids('PVZH_ANONYMOUS_FULLINFO_PERSONAS')),'anonymousPublic':t.get('watchVisibility','public')=='public' and pid in ids('PVZH_ANONYMOUS_PUBLIC_PERSONAS'),'names':{t['side']:t['name'],side:native_display_name(x) or side}}
            with r.pipeline() as pipe:
                if old:pipe.zrem(M.queue_key(old['content'],side),pid)
                for a,b,fac,data in ((web,pid,t['side'],json.dumps(sel,separators=(',',':'))),(pid,web,side,sd)):
                    pipe.delete(a+'-update',M.player_key(a));pipe.setex(a+'-sd',M.MATCH_TTL,data);pipe.setex(a+'-seed',M.MATCH_TTL,str(secrets.randbits(60)))
                    pipe.hset(M.player_key(a),mapping={'content':H.room_content(s),'faction':fac,'status':'matched','opponent':b,'session':rid,'match_type':'hybrid_test','last_seen':str(now)});pipe.expire(M.player_key(a),M.JOIN_TTL)
                    pipe.set(H.persona_key(a),rid,ex=H.TTL+180)
                pipe.set(PREFIX+'virtual:'+web,'1',ex=H.TTL+180)
                write(H.room_key(rid),s,H.TTL,pipe);write(H.INDEX,[q['id'] for q in rooms]+[rid],7*86400,pipe);write(k,assign(t,'web-native',rid,pt,s['recordBalance']),JOIN,pipe);pipe.execute()
            H.log('anonymous_paired',room=rid,side=t['side'],fingerprintVerified=verified)
            return M.paired(web)
    return None

def policy(mid):
    """Check current live policy, never trust a cached grant alone."""
    if not enabled() or not isinstance(mid,str) or not MATCH.fullmatch(mid):return False
    if os.environ.get('PVZH_CLOUD_PRODUCTION')=='1' and not hosted_spectator():return False
    if mid.startswith('web-'):
        s=read(W.PREFIX+mid[4:])
        if s is not None:return bool(s.get('anonymousFull'))
        import spectator
        e=spectator._entries.get(mid)
        return bool(e and e.get('retired') and e.get('retiredFull') and time.monotonic()-e['terminalAt']<600)
    s=H.room(mid[7:])
    if s:return bool(s.get('anonymousFull') and s.get('targetPlayerId') in ids('PVZH_ANONYMOUS_FULLINFO_PERSONAS'))
    import spectator
    e=spectator._entries.get(mid)
    if e and e.get('retired') and e['kind']=='web-native':
        return bool(e.get('retiredFull') and time.monotonic()-e['terminalAt']<600 and e.get('retiredPhone') in ids('PVZH_ANONYMOUS_FULLINFO_PERSONAS'))
    return bool(e and e['kind']=='native-native' and set(e['participants'])<=ids('PVZH_ANONYMOUS_FULLINFO_PERSONAS'))

def public_policy(mid):
    """Public discovery is stricter than full-state consent."""
    if not policy(mid):return False
    import spectator
    if mid.startswith('web-'):
        s=read(W.PREFIX+mid[4:])
    else:
        s=H.room(mid[7:])
    if s is not None:return bool(s.get('anonymousPublic',mid.startswith('web-')))
    e=spectator._entries.get(mid) or {}
    if e.get('kind')=='native-native':
        return bool(e.get('participants') and set(e['participants'])<=ids('PVZH_ANONYMOUS_PUBLIC_PERSONAS'))
    return bool(e.get('retiredPublic',mid.startswith('web-')))

def grant_allowed(grant):
    mid=grant and grant.get('matchId')
    if not policy(mid):return False
    if grant.get('public') and not public_policy(mid):return False
    key=grant.get('inviteKey')
    if key:
        invite=read(key)
        if not invite or invite.get('matchId')!=mid:return False
    return True

def viewer(t):
    if not enabled() or not t:return None
    grant=read(PREFIX+'view:'+hashed(t))
    return grant['matchId'] if grant_allowed(grant) else None

@bp.get('/capabilities')
def capabilities():
    hosted=os.environ.get('PVZH_CLOUD_PRODUCTION')=='1'
    import spectator
    return {'hosted':hosted,'unverifiedAndroidFingerprint':content_gate.UNVERIFIED_CARD_DATA or None,'bots':not hosted or hosted_bots('web') or hosted_bots(), 'webBots':not hosted or hosted_bots('web'), 'nativeBots':not hosted or hosted_bots(),'fullInformation':(hosted_spectator() and spectator.enabled()) if hosted else spectator.enabled(),'manualCompatibility':not hosted and H.allow_unattested(),'webQueue':W.hosted_queue_enabled() if hosted else os.environ.get('PVZH_WEBPLAY_ENABLED')=='1','balance':W.balance_available(),'autoRecordBalance':W.auto_record_balance(),'sandbox':W.sandbox_enabled() and (W.hosted_queue_enabled() if hosted else os.environ.get('PVZH_WEBPLAY_ENABLED')=='1'),'operatorSpectator':spectator.operator_enabled(),'spectatorInvites':spectator.enabled() and (not hosted or hosted_spectator())}

@bp.get('/matches')
def matches():
    import spectator
    if not spectator.enabled() or (os.environ.get('PVZH_CLOUD_PRODUCTION')=='1' and not hosted_spectator()):return {'matches':[],'publicViewingEnabled':False}
    with lock():reap_due()
    return {'publicViewingEnabled':True,'matches':[{**v,'visibility':'authorized-full-state'} for v in spectator.directory(public_policy)]}

def check_capture(mid):
    import spectator
    require(spectator.enabled() and policy(mid),'Full information not authorized',403)
    entry=spectator._entries.get(mid)
    require(entry is not None,'Match not captured yet',404)
    view=spectator._snapshot(entry)
    require(view.get('status') not in ('gone','fault'),'Match history unavailable',410)
    require(view.get('setup') is not None,'Match not captured yet',404)
    return entry

def player_access(mid,t):
    if not t:return False
    if mid.startswith('web-'):
        s=read(W.PREFIX+mid[4:])
        return bool(s and any(hmac.compare_digest(t,v) for v in s['tokens'].values()))
    return scoped_hybrid(H.room(mid[7:]),t)

def issue_grant(mid, *, public=False, invite_key=None):
    import spectator
    # Caller holds the broker lock; limit all active full-state viewers together.
    active=0
    for k in r.scan_iter(match=PREFIX+'view:*'):
        key=M.txt(k);grant=read(key)
        if grant_allowed(grant) and grant.get('matchId') in spectator._entries:active+=1
        else:r.delete(key)
    require(active<MAX_GRANTS,'Viewing grant limit',429)
    raw=token();grant={'matchId':mid,'public':public}
    if invite_key:grant['inviteKey']=invite_key
    write(PREFIX+'view:'+hashed(raw),grant,INVITE_TTL if invite_key else VIEW)
    return {'matchId':mid,'visibility':'authorized-full-state','spectatorToken':raw}

@bp.post('/watch')
def watch():
    rate('watch',60);mid=W.body().get('matchId');check_capture(mid)
    t=bearer();public=not bool(request.headers.get('Authorization'))
    if public:require(public_policy(mid),'Invite required or match is private',403)
    else:require(player_access(mid,t),'Invalid match player',403)
    with lock():
        require(policy(mid) and (not public or public_policy(mid)),'Viewing permission revoked',403)
        return issue_grant(mid,public=public)

def invite_owner(mid):
    import owner_auth
    t=bearer()
    require(player_access(mid,t) or owner_auth.authorized(),'Invalid match player or owner',403)

def live_invites(mid):
    import spectator
    count=0
    for k in r.scan_iter(match=PREFIX+'invite:*'):
        key=M.txt(k);invite=read(key)
        target=invite and invite.get('matchId')
        if target==mid or not policy(target) or target not in spectator._entries:r.delete(key)
        else:count+=1
    return count

@bp.post('/invite')
def issue_invite():
    rate('invite',30);mid=W.body().get('matchId');check_capture(mid);invite_owner(mid)
    with lock():
        require(policy(mid),'Viewing permission revoked',403)
        require(live_invites(mid)<MAX_INVITES,'Invite limit reached',429)
        raw=secrets.token_hex(10).upper();key=PREFIX+'invite:'+hashed(raw)
        write(key,{'matchId':mid},INVITE_TTL)
    return {'matchId':mid,'code':'-'.join(raw[i:i+5] for i in range(0,20,5)),'expiresIn':INVITE_TTL,'visibility':'authorized-full-state'}

@bp.post('/watch-invite')
def watch_invite():
    rate('watch-invite',60);raw=W.body().get('code')
    require(isinstance(raw,str) and len(raw)<=32,'Invalid or expired invite',403)
    raw=raw.strip().upper().replace('-','')
    require(INVITE_CODE.fullmatch(raw),'Invalid or expired invite',403)
    key=PREFIX+'invite:'+hashed(raw)
    with lock():
        invite=read(key);mid=invite and invite.get('matchId')
        require(policy(mid),'Invalid or expired invite',403)
        check_capture(mid)
        return issue_grant(mid,invite_key=key)

@bp.post('/invite/revoke')
def revoke_invite():
    rate('invite',30);mid=W.body().get('matchId')
    require(isinstance(mid,str) and MATCH.fullmatch(mid),'Invalid match ID')
    invite_owner(mid)
    with lock():live_invites(mid)
    return {'revoked':True}
