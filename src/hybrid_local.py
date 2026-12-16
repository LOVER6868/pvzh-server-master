"""Concurrent opt-in local Android/Web development matches. No public matchmaking API.
The operator approves the phone's own selection; web persona is allocated by server.
Uses the same native init and cursor relay handlers; never accepts an arbitrary sender.
"""
import base64, hmac, json, os, re, secrets, time
import hybrid_versions
from collections import Counter
from flask import Blueprint, current_app, g, request
from utils import r
from display_names import native_display_name
from match_board import web_board, TERRAIN_COMPONENT, PLAYER

bp=Blueprint('hybrid_local',__name__,url_prefix='/hybrid/v1')
KEY='hybrid:v1:room'; INDEX='hybrid:v2:rooms'; TTL=900; MAX_ROOMS=16
ROOM_ID=re.compile(r'[0-9a-f]{32}\Z')
HEX=re.compile(r'[0-9a-f]{64}\Z'); ID=re.compile(r'[0-9]{1,20}\Z')
ORIGINS={'http://127.0.0.1:8765','http://localhost:8765'}
ALLOWED={1,2,3,4,5,6,8,11,12} # independent mulligans; no random/extended plays

def enabled():
    if os.environ.get('PVZH_HYBRID_ENABLED')!='1':return False
    # A bad public configuration must not take over the legacy native queue.
    if os.environ.get('PVZH_CLOUD_PRODUCTION')=='1':
        return (all(os.environ.get(k)=='1' for k in ('PVZH_HYBRID_COEXIST','PVZH_HYBRID_REGISTRY','PVZH_CURSOR_RELAY','PVZH_CLOUD_LIMITS'))
                and len(os.environ.get('PVZH_HYBRID_TOKEN',''))>=24
                and not os.environ.get('PVZH_HYBRID_REGISTRY_FILE'))
    return True
def coexist():return os.environ.get('PVZH_HYBRID_COEXIST')=='1'
def open_rooms_enabled(): return os.environ.get('PVZH_HYBRID_OPEN_ROOMS')=='1'

def allow_unattested(): return os.environ.get('PVZH_HYBRID_ALLOW_UNATTESTED')=='1'
def native_verified(s,reported): return s.get('identityKind','native')=='native' and reported==s['digest']
def registry_required(): return os.environ.get('PVZH_HYBRID_REGISTRY')=='1'
def manual_allowed(s): return allow_unattested() and s.get('manualCompatibility',False)
def room_ids():
    raw=r.get(INDEX)
    return json.loads(raw) if raw else []

def room_key(rid):return 'hybrid:v2:room:'+rid

def room(rid=None):
    if rid is not None:
        if not isinstance(rid,str) or not ROOM_ID.fullmatch(rid):return None
        data=r.get(room_key(rid))
        return json.loads(data) if data else None
    rooms=all_rooms()
    return rooms[0] if len(rooms)==1 else None

def all_rooms():return [s for rid in room_ids() if (s:=room(rid)) is not None]

def persona_key(pid):return 'hybrid:v2:persona:'+pid

def save(s):
    r.set(room_key(s['id']),json.dumps(s,separators=(',',':')),ex=TTL)
    if s.get('anonymous'):r.set('anonymous:v1:virtual:'+s['web'],'1',ex=TTL+180)
    if coexist():
        for pid in (s['web'],s.get('targetPlayerId'),(s.get('candidate') or {}).get('pid')):
            if pid:r.set(persona_key(pid),s['id'],ex=TTL+180)

def touch_room(s):
    # In both local and coexistence modes, keep a waiting/active room alive
    # without rewriting its (potentially large) serialized initialization.
    # Finished rooms are bounded by their existing expiration.
    if s.get('nativeCompleted'):return
    key=room_key(s['id']);remaining=r.ttl(key)
    if not 0<=remaining<TTL-60:return
    from matchmaking import LOCK_NAME
    with r.lock(LOCK_NAME,timeout=5,blocking_timeout=2):
        if not 0<=r.ttl(key)<TTL-60:return
        r.expire(key,TTL)
        if s.get('anonymous'):r.expire('anonymous:v1:virtual:'+s['web'],TTL+180)
        if coexist():
            for pid in (s['web'],s.get('targetPlayerId'),(s.get('candidate') or {}).get('pid')):
                if pid:
                    owner=r.get(persona_key(pid))
                    if owner in (s['id'],s['id'].encode('ascii')):r.expire(persona_key(pid),TTL+180)


def index_rooms(ids):r.set(INDEX,json.dumps(ids),ex=7*86400)

def room_for_phone(pid,reported=''):
    if not pid:return None
    if coexist():
        if not isinstance(pid,str) or not ID.fullmatch(pid):return None
        rid=r.get(persona_key(pid))
        if isinstance(rid,bytes):rid=rid.decode('ascii')
        s=room(rid) if rid else None
        return s if s and pid in (s['web'],s.get('targetPlayerId'),(s.get('candidate') or {}).get('pid')) else None
    rooms=all_rooms()
    assigned=[s for s in rooms if pid==s['web'] or pid==(s.get('candidate') or {}).get('pid')]
    if assigned:return assigned[0] if len(assigned)==1 else None
    reserved=[s for s in rooms if pid==s.get('targetPlayerId')]
    if reserved:return reserved[0] if len(reserved)==1 else None
    open_rooms=[s for s in rooms if s['status']=='waiting' and not s.get('targetPlayerId') and not s.get('candidate')]
    if reported:
        matched=[s for s in open_rooms if native_verified(s,reported)]
        if len(matched)==1:return matched[0]
    if len(open_rooms)==1:return open_rooms[0]
    return None

def open_room_for_selection(side, reported, profile_id=None):
    if not open_rooms_enabled() or not HEX.fullmatch(reported):
        return None
    matches=[s for s in all_rooms()
             if s['status']=='waiting' and not s.get('targetPlayerId') and not s.get('candidate')
             and not s.get('manualCompatibility') and s['side']!=side
             and (profile_id is None or s.get('profileId')==profile_id)
             and native_verified(s,reported)]
    return matches[0] if len(matches)==1 else None


def log(event,**kw): print('[HYBRID] '+json.dumps({'event':event,**kw},separators=(',',':')),flush=True)
def error(msg,status=400): return {'error':msg},status
def gone():return {'error':'Room missing or expired','code':'ROOM_GONE'},404

def read_play(raw):
    # Restrict development web submissions to a single bounded GameCommandDto.Play.
    from pvp_play_wire import _varint
    if not isinstance(raw,str) or not 0<len(raw)<=1024: raise ValueError('Invalid Play payload')
    data=base64.b64decode(raw,validate=True);tag,i=_varint(data,0);size,i=_varint(data,i)
    if tag!=10 or size>len(data)-i: raise ValueError('Expected single Play')
    end=i+size;outer=data[end:];data=data[:end];level=None
    if outer:
        ext,j=_varint(outer,0);value,j=_varint(outer,j)
        if ext!=50001<<3 or j!=len(outer) or value>>32!=1 or value&0xffffffff>1024:raise ValueError('Invalid Level extension')
        level=(value&0xffffffff)-1
    fields={};targets=[]
    while i<len(data):
        tag,i=_varint(data,i);f=tag>>3
        if tag&7 or f not in (1,2,3,4,5) or (f!=3 and f in fields): raise ValueError('Unsupported Play field')
        v,i=_varint(data,i)
        if v>=1<<63:v-=1<<64
        if not -(1<<31)<=v<(1<<31):raise ValueError('Invalid int32')
        if f==3:targets.append(v)
        else:fields[f]=v
    if fields.get(2) not in (0,5) or len(targets)>1:raise ValueError('Unsupported actor or targets')
    fields.setdefault(5,0)
    if level is not None and fields[5]!=3:raise ValueError('Level metadata on non-play')
    if fields[5]==0 and (fields.get(1,-1)<0 or fields.get(4)!=0x4c560001 or len(targets)!=1 or not 0<=targets[0]<=1024):raise ValueError('Invalid hand mode')
    return {'side':'Plants' if fields[2]==5 else 'Zombies','type':fields[5],'instance':fields.get(1),'targets':targets,'order':fields.get(4),**({'levelEntry':level} if level is not None else {})}

def custom_play_allowed(s,cmd):return (cmd['type']!=0 and 'levelEntry' not in cmd) or s.get('rulesetMode')=='custom'

@bp.before_request
def guard():
    if request.headers.get('Origin') not in ORIGINS:return error('Origin not allowed',403)
    if request.method=='OPTIONS':return '',204
    if not enabled():return error('Hybrid pilot disabled',404)
    token=os.environ.get('PVZH_HYBRID_TOKEN','')
    if request.method=='POST' and (request.content_length is None or request.content_length>16384):return error('Request too large',413)
    import owner_auth
    if owner_auth.hosted():
        if owner_auth.authorized():return None
    elif len(token)>=24 and hmac.compare_digest(request.headers.get('Authorization',''),'Bearer '+token):return None
    import anonymous_matchmaking as A
    if A.enabled():
        if request.endpoint in ('hybrid_local.status','hybrid_local.init','hybrid_local.poll','hybrid_local.send','hybrid_local.leave','hybrid_local.result') and A.scoped_hybrid(get_room(),A.bearer()):return None
    return error('Owner password or assigned match credential required' if owner_auth.hosted() else 'Invalid local hybrid token',403)

@bp.after_request
def cors(response):
    if request.headers.get('Origin') in ORIGINS:
        response.headers['Access-Control-Allow-Origin']=request.headers['Origin'];response.headers['Vary']='Origin'
        response.headers['Access-Control-Allow-Methods']='GET, POST, OPTIONS';response.headers['Access-Control-Allow-Headers']='Content-Type, Authorization'
    response.headers['Cache-Control']='no-store';return response

def safe_deck(x):
    if not isinstance(x,dict):raise ValueError('Invalid profile')
    side=x.get('side');name=x.get('name');hero=x.get('heroId');asset=x.get('heroAssetId');cards=x.get('cards');powers=x.get('powers')
    if side not in ('Plants','Zombies') or not isinstance(name,str) or not 1<=len(name)<=32 or not name.isprintable():raise ValueError('Invalid player name or side')
    if not isinstance(hero,str) or not re.fullmatch(r'[A-Za-z0-9_]{1,64}',hero) or not isinstance(asset,str) or not re.fullmatch(r'Prefabs/Heroes/[A-Za-z0-9_/-]{1,120}',asset):raise ValueError('Invalid native hero asset')
    if not isinstance(cards,list) or len(cards)!=40 or not isinstance(powers,list) or len(powers)!=4 or len(set(powers))!=4 or any(type(v)!=int or not 0<v<2**31 for v in cards+powers):raise ValueError('Use a complete 40-card deck and four powers')
    if max(Counter(cards).values())>4:raise ValueError('At most four copies of each card')
    return side,name,hero,asset,cards,powers

def selection_for(pid,profile):
    side,name,hero,asset,cards,powers=profile
    return {'PlayerId':pid,'DeckId':'hybrid-local','HeroId':hero,'HeroAssetId':asset,'HeroLevel':-1,'Faction':side,'PlayerName':name,'RankLastSeason':50,'CanMulligan':True,'TrackingSamplingKey':0,'IsTracked':False,'Deck':{'main':dict(Counter(map(str,cards))),'super':dict(Counter(map(str,powers)))}}

def board_for(s):
    b=web_board(s['id'] if s and not s.get('practice') else None)
    if s and s.get('practice'):
        for side in ('Plants','Zombies'):
            b['settings'][side].update(s['practiceSetup'][side])
        if s.get('practiceTerrain') is not None:b['terrain']=list(s['practiceTerrain'])
    return b

def snapshot(s):
    candidate=s.get('candidate')
    return {'room':s['id'],'status':s['status'],'side':s['side'],'digest':s['digest'],'identityKind':s.get('identityKind','native'),'versionId':s['versionId'],'manualCompatibility':s.get('manualCompatibility',False),'rulesetMode':s.get('rulesetMode'),'board':board_for(s),'candidate':({'side':candidate['side'],'name':candidate['name'],'fingerprintVerified':candidate['verified']} if candidate else None),'initial':s.get('initial'),'names':s.get('names',{}),'fault':s.get('fault'),'profileId':s.get('profileId'),'profileLabel':s.get('profileLabel'),'targetPlayerId':s.get('targetPlayerId'),'recordBalance':s.get('recordBalance',False),'practice':s.get('practice',False)}

def get_room():
    x=request.args if request.method=='GET' else request.get_json(silent=True)
    rid=x.get('room') if hasattr(x,'get') else None
    return room(rid) if rid else None

@bp.get('/versions')
def versions():return {'profiles':hybrid_versions.all_profiles()}

@bp.post('/versions')
def register_version():
    from matchmaking import LOCK_NAME
    with r.lock(LOCK_NAME,timeout=5,blocking_timeout=2):
        try:return hybrid_versions.register(request.get_json(silent=True) or {}),201
        except ValueError as exc:return error(str(exc))

@bp.post('/rooms')
def create():
    from matchmaking import LOCK_NAME,state
    x=request.get_json(silent=True) or {}
    digest=x.get('digest');version=x.get('versionId')
    kind=x.get('identityKind','native');manual=x.get('manualCompatibility',False);mode=x.get('rulesetMode')
    if not isinstance(digest,str) or not HEX.fullmatch(digest) or kind not in ('native','catalog') or type(manual)!=bool:return error('Invalid ruleset identity')
    if manual and not allow_unattested():return error('Manual native compatibility is disabled on this server',403)
    if kind=='native' and version not in ('custom','p-'+digest):return error('Select the installed verified custom workspace or an original native-fingerprint package.')
    if kind=='catalog' and (not manual or not isinstance(version,str) or not re.fullmatch(r'(?:stock|custom|v-[0-9a-f]{64})',version)):return error('Select a base game or saved version and explicit manual compatibility')
    if manual and mode not in ('stock','custom'):return error('Select the matching game ruleset mode')
    target=x.get('targetPlayerId') or None;track=x.get('recordBalance',False);practice=x.get('practice',False)
    if target is not None and (not isinstance(target,str) or not ID.fullmatch(target)):return error('Invalid target player ID')
    if coexist() and not target and not open_rooms_enabled():return error('Shared server rooms require a reserved Android player ID')
    if coexist() and not target and (manual or kind!='native'):return error('General hosted rooms require a verified native fingerprint')
    if type(track)!=bool or type(practice)!=bool or (track and practice):return error('Practice sessions cannot record Balance')
    import web_crossplay as W
    if W.auto_record_balance() and not practice:
        if not W.balance_available():return error('Automatic Balance recording unavailable',409)
        track=True
    setup=x.get('practiceSetup');terrain=x.get('practiceTerrain')
    if practice:
        if not target or x.get('practiceConsent') is not True:return error('Practice requires a reserved phone and explicit agreement from both players')
        if not isinstance(setup,dict) or set(setup)!= {'Plants','Zombies'}:return error('Invalid practice setup')
        if terrain is not None and (not isinstance(terrain,list) or len(terrain)!=5 or any(not isinstance(t,str) or t not in TERRAIN_COMPONENT for t in terrain)):return error('Invalid practice terrain: use five Grass, Highground or Water lanes')
        for side in setup:
            v=setup[side]
            if not isinstance(v,dict) or not {'life','startMeter'} <= set(v) or set(v)-{'life','startMeter','resource','drawPerTurn','hand','powers','maxHand'}:return error('Invalid practice setup fields')
            for key,low,high in [('life',1,100),('startMeter',0,80),('resource',1,20),('drawPerTurn',1,4),('hand',1,8),('powers',1,4),('maxHand',4,10)]:
                if key in v and (type(v[key])!=int or not low<=v[key]<=high):return error('Invalid practice '+key)
            if v.get('hand',PLAYER['hand'])+v.get('powers',PLAYER['powers'])>v.get('maxHand',PLAYER['maxHand']):return error('Opening cards and powers must fit in the hand')
    elif setup is not None or terrain is not None:return error('Practice setup requires practice mode')
    import balance_recording
    track=track and balance_recording.accepting()
    if track:
        import balance
        if not balance.enabled():return error('Balance is disabled on this server',409)
    registered=hybrid_versions.get(x.get('profileId')) if x.get('profileId') else None
    if registry_required() or x.get('profileId'):
        if not registered or any(registered[k]!=v for k,v in [('digest',digest),('versionId',version),('identityKind',kind),('rulesetMode',mode)]):return error('Register the exact version profile first',409)
    try:profile=safe_deck(x)
    except (ValueError,TypeError):return error('Select a valid complete native deck, hero, and display name.')
    with r.lock(LOCK_NAME,timeout=5,blocking_timeout=2):
        rooms=all_rooms()
        if r.get(KEY):return error('Legacy single room remains; close it using Phase 2d before upgrade or let it expire.',409)
        import cloud_resources
        cap=cloud_resources.config()['hybridRooms'] if cloud_resources.enabled() else MAX_ROOMS
        if len(rooms)>=cap:return error('Hybrid room limit reached',409)
        pressure=cloud_resources.admission(optional=track or practice)
        if pressure:return error(pressure,503)
        if coexist() and state(target):return error('Reserved player already has a native session; finish it first',409)
        if target and any(target in (s.get('targetPlayerId'),(s.get('candidate') or {}).get('pid'),s['web']) for s in rooms):return error('This player already has a room',409)
        if not target and any(s['status']=='waiting' and not s.get('targetPlayerId') and not s.get('candidate') and (manual or s.get('manualCompatibility') or kind!='native' or s.get('identityKind')!='native' or s['digest']==digest) for s in rooms):return error('Ambiguous open queue; reserve by player ID or close the overlapping room.',409)
        pid=str(secrets.randbelow(10**15)+10**15)
        if state(pid) or pid==target or any(pid in (s['web'],s.get('targetPlayerId'),(s.get('candidate') or {}).get('pid')) for s in rooms):return error('Allocated test persona collided; retry',409)
        s={'id':secrets.token_hex(16),'status':'waiting','side':profile[0],'digest':digest,'versionId':version,'identityKind':kind,'manualCompatibility':manual,'rulesetMode':mode,'web':pid,'selection':selection_for(pid,profile),'candidate':None,'sendId':0,'lastSend':None,'profileId':registered['profileId'] if registered else None,'profileLabel':registered['label'] if registered else None,'targetPlayerId':target,'recordBalance':track,'practice':practice,'practiceSetup':setup,'practiceTerrain':terrain}
        save(s);index_rooms([q['id'] for q in rooms]+[s['id']]);log('armed',room=s['id'],side=s['side'],digest=digest)
        return snapshot(s),201

# Called only by native matchmaking handlers after selection/persona validation.
def offer_phone(pid,side,sd,allow_open=False):
    from matchmaking import LOCK_NAME,state,waiting,paired,fail,recently_seen,JOIN_TTL
    if not ID.fullmatch(pid):return fail('Invalid native test identity',403)
    with r.lock(LOCK_NAME,timeout=5,blocking_timeout=2):
        reported=request.headers.get('X-PvZH-Content-SHA256','')
        s=room_for_phone(pid,reported)
        from version_routes import selected
        route=selected()
        if not s and allow_open:
            if state(pid):return None
            s=open_room_for_selection(side,reported,route['profileId'] if route else None)
            if not s:return None
        if not s:return fail('No unambiguous Android/Web room; reserve by player ID',403 if all_rooms() else 409)
        if route and s.get('profileId')!=route['profileId']:return fail('Version profile mismatch',409)
        if s.get('targetPlayerId') and pid!=s['targetPlayerId']:return fail('This room is reserved for another player',403)
        if pid==s['web'] or side==s['side']:return fail('Choose opposite faction on the test phone',409)
        candidate=s.get('candidate')
        if candidate and candidate['pid']!=pid:return fail('Another phone is awaiting approval',403)
        if s['status']=='paired':
            st=state(pid)
            if st.get('session')==s['id'] and st.get('status')=='matched' and recently_seen(st,JOIN_TTL):return paired(s['web'])
            return fail('Already paired; close the old room before restarting',409)
        if s['status']!='waiting':return fail('Hybrid room stopped',409)
        if state(pid):return fail('Phone has an existing native session; use a fresh test session',409)
        x=json.loads(sd);deck=x.get('Deck',{});main=deck.get('main',{});powers=deck.get('super',{})
        try:
            if x.get('Faction')!=side or not isinstance(main,dict) or not isinstance(powers,dict) or sum(main.values())!=40 or sum(powers.values())!=4 or len(powers)!=4 or any(type(n)!=int or not 1<=n<=4 for n in main.values()) or any(n!=1 for n in powers.values()):raise ValueError()
            if not all(str(k).isdecimal() and 0<int(k)<2**31 for k in [*main,*powers]) or not isinstance(x.get('HeroAssetId'),str) or not x['HeroAssetId']:raise ValueError()
        except (TypeError,ValueError):return fail('Phone must use a complete native deck',400)
        verified=native_verified(s,request.headers.get('X-PvZH-Content-SHA256'))
        if not verified and not manual_allowed(s):return fail('Native fingerprint required',403)
        s['candidate']={'pid':pid,'side':side,'sd':sd,'name':native_display_name(x) or side,'verified':verified,'seen':time.time()};save(s)
        if not candidate:log('phone_waiting',room=s['id'],side=side,fingerprintVerified=verified)
        return waiting()

def phone_poll(pid):
    from matchmaking import waiting,fail
    s=room_for_phone(pid,request.headers.get('X-PvZH-Content-SHA256',''));candidate=s and s.get('candidate')
    if s and s['status']=='waiting' and candidate and candidate['pid']==pid:
        from matchmaking import LOCK_NAME
        with r.lock(LOCK_NAME,timeout=5,blocking_timeout=2):
            fresh=room(s['id'])
            if fresh and fresh['id']==s['id'] and fresh['status']=='waiting':
                fresh['candidate']['seen']=time.time();save(fresh)
        return waiting()
    if s and s['status']=='paired' and candidate and candidate['pid']==pid:return None
    return fail('No approved Android/Web room',403)

# Opt-in native route gate, not used by ordinary server profiles.
def native_guard():
    from matchmaking import fail
    endpoint=request.endpoint or ''
    if not (endpoint.startswith('matchmaking.') or endpoint.startswith('pvp.')):return None
    if endpoint in ('matchmaking.query_stats','pvp.history','pvp.player_pvp_data') or endpoint.startswith('pvp.balance_'):return None
    pid=request.headers.get('eadp-persona-id','')
    if pid and ID.fullmatch(pid) and r.get('anonymous:v1:virtual:'+pid):return fail('Virtual identity is internal only',403)
    if not enabled():return None
    if os.environ.get('PVZH_ANONYMOUS_LOCAL')=='1' and endpoint=='matchmaking.make_match':
        import anonymous_matchmaking as A
        A.retire_native(pid)
    s=room_for_phone(pid,request.headers.get('X-PvZH-Content-SHA256',''))
    if not s:
        if coexist():return None
        return fail('No local hybrid room armed or assigned',403 if all_rooms() else 409)
    from version_routes import selected
    route=selected()
    if route and s.get('profileId')!=route['profileId']:return fail('Version profile mismatch',409)
    if s.get('targetPlayerId') and pid!=s['targetPlayerId']:return fail('This room is reserved for another player',403)
    candidate=s.get('candidate');reported=request.headers.get('X-PvZH-Content-SHA256','')
    if s.get('identityKind','native')=='native' and reported and reported!=s['digest']:
        log('rejected',route=endpoint,reason='CardDataMismatch');return fail('CardDataMismatch',409)
    from content_gate import UNVERIFIED_CARD_DATA
    pool = s.get('unverifiedAndroidPoolFingerprint')
    if not pool and s.get('unverifiedAndroidPool'):
        pool = s['digest']  # Rooms admitted before Web rules were decoupled.
    if pool and reported:
        return fail('CardDataMismatch',409)
    in_unverified_pool = (s.get('anonymous') and pool and not route and not reported and
                          pool == UNVERIFIED_CARD_DATA)
    if not native_verified(s,reported) and not manual_allowed(s) and not in_unverified_pool:
        log('rejected',route=endpoint,reason='NativeFingerprintRequired');return fail('CardDataNotInstalled: native content hash required or arm a manual compatibility room',403)
    if not ID.fullmatch(pid) or pid==s['web'] or (candidate and candidate['pid']!=pid):return fail('Not the selected test phone',403)
    if s.get('nativeCompleted') and endpoint not in ('pvp.complete_game','pvp.stock_win_game'):return fail('Match already completed',409)
    if endpoint=='matchmaking.make_match' and s['status'] in ('waiting','paired'):return None
    if endpoint=='matchmaking.match_poll' and s['status'] in ('waiting','paired'):return None
    if endpoint=='matchmaking.cancel_match' and s['status']=='waiting':return fail('Close the armed room in Web Lab',409)
    if s['status']!='paired' or not candidate or candidate['pid']!=pid:return fail('Phone approval required',403)
    if endpoint=='pvp.pvp_send_update':
        try:
            play=read_play((request.get_json(silent=True) or {}).get('p'))
            if play['side']!=candidate['side'] or play['type'] not in range(15) or not custom_play_allowed(s,play):raise ValueError()
        except (TypeError,ValueError):return fail('Unsupported native pilot Play',403)
    if endpoint not in ('matchmaking.join_match','matchmaking.cancel_match','pvp.init_game','pvp.pvp_send_update','pvp.pvp_poll','pvp.complete_game','pvp.stock_win_game'):return fail('Route not enabled for hybrid pilot',403)
    return None

def room_content(s):return 'hybrid-profile:'+s['profileId'] if s.get('profileId') else (s['digest'] if s.get('identityKind','native')=='native' else 'web-catalog:'+s['digest'])

def content_digest():
    s=room_for_phone(request.headers.get('eadp-persona-id',''),request.headers.get('X-PvZH-Content-SHA256',''));return room_content(s) if s else None

@bp.post('/approve')
def approve():
    from matchmaking import LOCK_NAME,state,player_key,JOIN_TTL,MATCH_TTL
    x=request.get_json(silent=True) or {}
    with r.lock(LOCK_NAME,timeout=5,blocking_timeout=2):
        s=get_room();c=s and s.get('candidate')
        if not s:return gone()
        if not c or s['status']!='waiting':return error('No waiting phone',409)
        if time.time()-c['seen']>90:return error('Phone selection expired; queue again',409)
        if not c['verified'] and (not manual_allowed(s) or x.get('manualConfirm') is not True):return error('Confirm the exact same native card_data bundle is installed on both sides',409)
        import web_crossplay as W
        if s.get('recordBalance') and os.environ.get('PVZH_AUTO_RECORD_BALANCE')!='1' and x.get('balanceConfirm') is not True:return error('Confirm both participants agreed to Balance recording',409)
        if s.get('practice') and x.get('practiceConfirm') is not True:return error('Confirm both participants agreed to the practice setup',409)
        if state(c['pid']) or state(s['web']):return error('A participant has another match',409)
        for pid,peer,side,sd in ((s['web'],c['pid'],s['side'],json.dumps(s['selection'],separators=(',',':'))),(c['pid'],s['web'],c['side'],c['sd'])):
            r.delete(pid+'-update');r.setex(pid+'-sd',MATCH_TTL,sd);r.setex(pid+'-seed',MATCH_TTL,str(secrets.randbits(60)))
            r.hset(player_key(pid),mapping={'content':room_content(s),'faction':side,'status':'matched','opponent':peer,'session':s['id'],'match_type':'hybrid_test','last_seen':str(time.time())});r.expire(player_key(pid),JOIN_TTL)
        s['status']='paired';s['names']={s['side']:s['selection']['PlayerName'],c['side']:c['name']};save(s);log('approved',room=s['id'],fingerprintVerified=c['verified'])
    return snapshot(s)

def internal(s,fn,path,body):
    # Only the fixed web identity allocated to this room is ever used. No caller-supplied sender.
    app=current_app._get_current_object()
    with app.test_request_context(path,method='POST',json=body,headers={'eadp-persona-id':s['web'],**({'X-PvZH-Content-SHA256':s['digest']} if s.get('identityKind','native')=='native' else {})}):
        g.pvzh_content_digest=room_content(s);g.pvzh_hybrid_web=True;out=fn();resp=app.make_response(out)
        return resp.get_json(),resp.status_code

@bp.get('/status')
def status():
    s=get_room()
    if not s:return gone()
    if s['status']=='waiting':touch_room(s)
    return snapshot(s)

@bp.post('/init')
def init():
    from pvp import init_game
    from matchmaking import LOCK_NAME,state
    s=get_room()
    if not s:return gone()
    if s['status']!='paired':return error('Approve the phone first',409)
    if s.get('initial'):return snapshot(s)
    data,code=internal(s,init_game,'/pvp/v1/initGame',{'gi':s['candidate']['pid']})
    if code!=200 or data.get('ty')!='InitialGameState':return error(data.get('error','Native initialization rejected'),code if code!=200 else 409)
    with r.lock(LOCK_NAME,timeout=5,blocking_timeout=2):
        fresh=room(s['id'])
        if not fresh:return gone()
        if fresh['id']!=s['id'] or fresh['status']!='paired':return error('Room closed',409)
        fresh['initial']=data;save(fresh);log('web_initial',room=s['id'],board=board_for(fresh),rng=data['rngSeedData']);return snapshot(fresh)

@bp.post('/poll')
def poll():
    from pvp import pvp_poll
    import cursor_relay
    from matchmaking import state
    s=get_room();x=request.get_json(silent=True) or {};cursor=x.get('cursor');after=x.get('after')
    if not s:return gone()
    if s['status']!='paired' or not s.get('initial'):return error('Not initialized',409)
    if type(cursor)!=int or not 0<=cursor<=2048 or type(after)!=int or not 0<=after<=2048:return error('Invalid cursor')
    if s.get('nativeCompleted'):
        data={'l':cursor,'m':[]}
    else:
        data,code=internal(s,pvp_poll,'/pvp/v1/pvpPoll',{'l':cursor})
        if code!=200:
            fresh=room(s['id'])
            if not fresh:return gone()
            if fresh['id']!=s['id'] or not fresh.get('nativeCompleted'):
                if fresh.get('anonymous') and code in (403,410):
                    from matchmaking import LOCK_NAME
                    import anonymous_matchmaking as A
                    with r.lock(LOCK_NAME,timeout=5,blocking_timeout=2):
                        current=room(s['id'])
                        if current and current.get('anonymous') and not current.get('nativeCompleted') and any(state(p).get('session')!=current['id'] for p in (current['web'],current['targetPlayerId'])):
                            A.close_native(current)
                            return gone()
                return error(data.get('error','Native poll failed'),code)
            s=fresh;data={'l':cursor,'m':[]}
    import cloud_resources
    if cloud_resources.enabled():
        trace=cursor_relay.command_slice(s['id'],after)
        if not trace['complete']:return error('Ordered command capture exceeded its bound or contains an unsupported message',409)
        plays,total=trace['plays'],trace['total']
    else:
        trace=cursor_relay.accepted_commands(s['id'])
        if trace is not None and not trace['complete']:return error('Ordered command capture exceeded its bound or contains an unsupported message',409)
        full=trace['plays'] if trace else [];plays,total=full[after:after+32],len(full)
    if after>total:return error('Ordered command capture was lost',409)
    touch_room(s)
    return {'cursor':data['l'],'messages':data['m'],'plays':plays,'total':total,'phoneReady':not s.get('nativeCompleted') and state(s['candidate']['pid']).get('status')=='playing','nativeCompleted':bool(s.get('nativeCompleted'))}

@bp.post('/send')
def send():
    from pvp import pvp_send_update
    from matchmaking import state,LOCK_NAME
    s=get_room();x=request.get_json(silent=True) or {};seq=x.get('id');raw=x.get('p')
    if not s:return gone()
    if s['status']!='paired' or not s.get('initial'):return error('Not initialized',409)
    if state(s['candidate']['pid']).get('status')!='playing':return error('Phone not initialized',409)
    try:cmd=read_play(raw)
    except (ValueError,TypeError):return error('Invalid native Play')
    if cmd['side']!=s['side'] or cmd['type'] not in ALLOWED|{0} or not custom_play_allowed(s,cmd):return error('Play not allowed for assigned web side',403)
    if type(seq)!=int or not 1<=seq<=2048:return error('Invalid Play ID')
    # Dedicated send lock avoids concurrent sends; no global matchmaking lock while calling native handler.
    with r.lock('hybrid:v2:send-lock:'+s['id'],timeout=10,blocking_timeout=2):
        s=get_room()
        if not s:return gone()
        if s['status']!='paired' or s.get('nativeCompleted'):return error('Room closed',409)
        if seq==s['sendId'] and s['lastSend']==raw:return {'accepted':True,'id':seq}
        if seq!=s['sendId']+1:return error('Unexpected Play ID',409)
        data,code=internal(s,pvp_send_update,'/pvp/v1/pvpSendUpdate',{'gi':s['candidate']['pid'],'ty':'Play','p':raw,'playId':str(seq-1)})
        if code!=200 or data.get('ty')!='PlayResponse':return error(data.get('error','Play rejected'),code if code!=200 else 409)
        # Existing relay deduplicates stable ID if response lost before this commit.
        with r.lock(LOCK_NAME,timeout=5,blocking_timeout=2):
            fresh=room(s['id'])
            if not fresh:return gone()
            if fresh['id']!=s['id'] or fresh['status']!='paired':return error('Room closed after send; stop test',409)
            fresh['sendId']=seq;fresh['lastSend']=raw;save(fresh)
        return {'accepted':True,'id':seq}

@bp.post('/result')
def result():
    import cursor_relay
    from pvp import finish_balance
    from matchmaking import LOCK_NAME
    x=request.get_json(silent=True) or {}
    with r.lock(LOCK_NAME,timeout=5,blocking_timeout=2):
        s=get_room()
        if not s:return gone()
        if s['status']!='paired' or not s.get('initial') or not s.get('recordBalance') or s.get('practice'):return error('No opted-in Balance match',409)
        if x.get('winner') not in ('Plants','Zombies') or type(x.get('sequence'))!=int:return error('Invalid client result')
        trace=cursor_relay.accepted_commands(s['id'])
        if not trace or not trace['complete'] or len(trace['plays'])!=x['sequence']:return error('Result must follow the complete accepted stream',409)
        conceded=cursor_relay.accepted_concession(s['id'])
        if conceded in ('Plants','Zombies') and conceded==x['winner']:return error('Result disagrees with accepted concession',409)
        if s.get('reportedWinner') and s['reportedWinner']!=x['winner']:return error('Conflicting result',409)
        s['reportedWinner']=x['winner'];save(s)
        finish_balance(s['id'],reason='web_client_completion',winner=x['winner'],conceded_by=conceded)
        return {'accepted':True,'confidence':'accepted_concession' if conceded else 'client_reported'}

@bp.post('/leave')
def leave():
    from matchmaking import LOCK_NAME,cleanup_session,state
    with r.lock(LOCK_NAME,timeout=5,blocking_timeout=2):
        rid=(request.get_json(silent=True) or {}).get('room')
        if not isinstance(rid,str) or not ROOM_ID.fullmatch(rid):return error('Invalid room ID')
        s=room(rid)
        if not s:
            ids=room_ids()
            if rid in ids:index_rooms([x for x in ids if x!=rid])
            return {'closed':True,'alreadyClosed':True}
        if s.get('anonymous'):
            if s.get('recordBalance') and s.get('reportedWinner'):
                from pvp import finish_balance
                finish_balance(s['id'],reason='client_completion',winner=s['reportedWinner'])
            import anonymous_matchmaking as A
            A.close_native(s);log('closed',room=s['id']);return {'closed':True}
        if s.get('recordBalance') and s.get('nativeCompleted'):
            from pvp import finish_balance
            finish_balance(s['id'],reason='client_completion',winner=s.get('reportedWinner'))
        if state(s['web']).get('session')==s['id']:cleanup_session(s['web'])
        else:
            pid=(s.get('candidate') or {}).get('pid')
            if pid and state(pid).get('session')==s['id']:cleanup_session(pid)
        if coexist():
            for pid in (s['web'],s.get('targetPlayerId'),(s.get('candidate') or {}).get('pid')):
                if pid and r.get(persona_key(pid)) in (s['id'],s['id'].encode('ascii')):r.delete(persona_key(pid))
        r.delete(room_key(s['id']));index_rooms([rid for rid in room_ids() if rid!=s['id']]);log('closed',room=s['id']);return {'closed':True}

@bp.get('/health')
def health():
    rooms=all_rooms();return {'enabled':True,'board':web_board(),'room':snapshot(rooms[0]) if len(rooms)==1 else None,'rooms':[snapshot(s) for s in rooms],'allowUnattested':allow_unattested(),'registryRequired':registry_required()}
