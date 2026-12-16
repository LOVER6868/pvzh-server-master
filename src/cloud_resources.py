"""Opt-in resource policy. Never evicts accounts or deletes unexported records."""
import os,time,hmac
from pathlib import Path
from threading import Lock
from flask import Blueprint,request
from utils import r

bp=Blueprint('cloud_resources',__name__,url_prefix='/cloud/v1')
_lock=Lock();_cached=None;_cached_at=0

def enabled():return os.environ.get('PVZH_CLOUD_LIMITS')=='1'
def integer(name,default,lo,hi):
    try:v=int(os.environ.get(name,str(default)))
    except ValueError:raise RuntimeError('Invalid '+name)
    if not lo<=v<=hi:raise RuntimeError('Out of range '+name)
    return v

def config():
    return {'enabled':enabled(),'memoryBudgetBytes':integer('PVZH_CLOUD_MEMORY_BYTES',30000000,1000000,2**40),'softBytes':integer('PVZH_CLOUD_SOFT_BYTES',18000000,100000,2**40),'hardBytes':integer('PVZH_CLOUD_HARD_BYTES',24000000,100000,2**40),'hybridRooms':integer('PVZH_CLOUD_HYBRID_ROOMS',8,1,16),'webRooms':integer('PVZH_CLOUD_WEB_ROOMS',8,1,16),'outboxBytes':integer('PVZH_CLOUD_OUTBOX_BYTES',2000000,1024,2**31),'outboxRecords':integer('PVZH_CLOUD_OUTBOX_RECORDS',128,1,256),'redisPoolPerWorker':os.environ.get('PVZH_REDIS_MAX_CONNECTIONS'),'monthlyBandwidthTargetBytes':4000000000,'opsSoft':integer('PVZH_CLOUD_OPS_SOFT',0,0,1000000),'opsHard':integer('PVZH_CLOUD_OPS_HARD',0,0,1000000),'production':os.environ.get('PVZH_CLOUD_PRODUCTION')=='1'}

def info(section,keys):
    try:
        data=r.info(section)
        return {k:data.get(k) for k in keys}
    except Exception:return dict.fromkeys(keys)

def memory():
    global _cached,_cached_at
    with _lock:
        now=time.monotonic()
        if _cached_at and now-_cached_at<5:return _cached
        _cached=info('memory',('used_memory','used_memory_dataset','maxmemory'))
        _cached_at=now;return _cached

_stats_cached=None;_stats_at=0

def admission_ops():
    global _stats_cached,_stats_at
    with _lock:
        now=time.monotonic()
        if not _stats_at or now-_stats_at>=5:
            _stats_cached=info('stats',('instantaneous_ops_per_sec',))['instantaneous_ops_per_sec'];_stats_at=now
        return _stats_cached

def production_issues():
    """Configuration-only; never performs provider/network checks."""
    c=config(); issues=[]
    if not c['enabled']:issues.append('Cloud resource limits disabled')
    if not c['softBytes']<c['hardBytes']<=c['memoryBudgetBytes']:issues.append('Invalid memory thresholds')
    if c['opsHard'] and not 0<c['opsSoft']<c['opsHard']:issues.append('Invalid throughput thresholds')
    if c['opsSoft'] and not c['opsHard']:issues.append('Hard throughput threshold missing')
    if os.environ.get('PVZH_HYBRID_ENABLED')=='1':
        for key in ('PVZH_HYBRID_COEXIST','PVZH_HYBRID_REGISTRY','PVZH_CURSOR_RELAY'):
            if os.environ.get(key)!='1':issues.append(key+' must be enabled for shared cloud hybrid')
        if len(os.environ.get('PVZH_HYBRID_TOKEN',''))<24:issues.append('Hybrid operator token missing or too short')
        if os.environ.get('PVZH_HYBRID_REGISTRY_FILE'):issues.append('Registry file configured; use Redis on ephemeral cloud filesystem')
    if os.environ.get('PVZH_WEBPLAY_ENABLED')=='1':issues.append('Unauthenticated Web/Web room creation enabled; keep disabled on public production server')
    if len(os.environ.get('PVZH_BALANCE_TOKEN',''))<24:issues.append('Balance operator token missing or too short')
    if os.environ.get('PVZH_BALANCE_TOKEN') and os.environ.get('PVZH_BALANCE_TOKEN')==os.environ.get('PVZH_HYBRID_TOKEN'):issues.append('Use distinct Balance and hybrid tokens')
    if os.environ.get('PVZH_BALANCE_DURABLE')!='1':issues.append('Balance durable outbox disabled')
    if os.environ.get('PVZH_BALANCE_RETENTION_SECONDS','0')!='0':issues.append('Automatic unexported Balance deletion configured')
    try:
        if not 1<=int(c['redisPoolPerWorker'] or 0)<=8:issues.append('Set Redis connection pool to 1–8 per worker')
    except ValueError:issues.append('Invalid Redis pool size')
    return issues

def admission(optional=False):
    c=config()
    if c['production'] and production_issues():return 'Cloud production configuration unsafe; new test rooms paused'
    if not enabled():return None
    used=memory()['used_memory']
    if not c['softBytes']<c['hardBytes']<=c['memoryBudgetBytes']:return 'Invalid cloud memory thresholds'
    if type(used) is not int:return 'Redis memory metric unavailable; new cloud test rooms paused'
    if used>=c['hardBytes']:return 'Cloud memory admission limit reached'
    if optional and used>=c['softBytes']:return 'Cloud memory soft limit reached; optional recording/practice paused'
    if c['opsHard'] or c['opsSoft']:
        if not 0<c['opsSoft']<c['opsHard']:return 'Invalid throughput thresholds'
        ops=admission_ops()
        if type(ops) is not int:return 'Redis throughput metric unavailable; new cloud test rooms paused'
        if ops>=c['opsHard']:return 'Cloud throughput admission limit reached'
        if optional and ops>=c['opsSoft']:return 'Cloud throughput soft limit reached; optional sessions paused'
    return None

def authorized():
    token=os.environ.get('PVZH_BALANCE_TOKEN','')
    return len(token)>=24 and hmac.compare_digest(request.headers.get('Authorization',''),'Bearer '+token)

@bp.get('/resources')
def resources():
    if not authorized():return {},404
    from hybrid_local import room_ids
    import hybrid_versions
    import balance
    # No keys, secrets, player IDs, room contents or Redis endpoint returned.
    out={'measuredAt':time.time(),'limits':config(),'memory':memory(),'stats':info('stats',('instantaneous_ops_per_sec','total_net_input_bytes','total_net_output_bytes','instantaneous_input_kbps','instantaneous_output_kbps','uptime_in_seconds')),'clients':info('clients',('connected_clients','blocked_clients')),'server':info('server',('uptime_in_seconds',)),'providerBilling':None}
    from version_routes import aliases
    out['nativeVersionRoutes']=aliases()
    import owner_auth, spectator, web_crossplay
    out['ownerPasswordConfigured']=owner_auth.configured()
    out['autoRecordBalance']=web_crossplay.auto_record_balance()
    out['operatorSpectator']=spectator.operator_enabled()
    out['versionRegistrySource']='card_content_gate.json' if owner_auth.hosted() else 'operator-registry'
    out['readiness']={'configurationIssues':production_issues(),'productionMode':config()['production'],'providerLimitsVerified':False,'backupRestoreVerified':False,'publicAuthenticationReady':False}
    try:
        # Linux current RSS, not provider RAM billing or container-wide memory.
        fields=Path('/proc/self/status').read_text().splitlines()
        rss=next(line for line in fields if line.startswith('VmRSS:'))
        out['process']={'rssBytes':int(rss.split()[1])*1024,'pidScope':'current worker'}
    except (OSError,StopIteration,ValueError,IndexError):out['process']={'rssBytes':None,'pidScope':'current worker'}
    try:out['hybridIndexedRooms']=len(room_ids());out['registeredVersions']=len(hybrid_versions.all_profiles());out['outbox']=balance.storage()[0];out['durableBalance']=os.environ.get('PVZH_BALANCE_DURABLE')=='1'
    except Exception:out['partial']=True
    return out,200,{'Cache-Control':'no-store'}

@bp.get('/registry-backup')
def registry_backup():
    if not authorized():return {},404
    import hybrid_versions
    return {'schemaVersion':1,'exportedAt':time.time(),'profiles':hybrid_versions.all_profiles()},200,{'Cache-Control':'no-store'}

@bp.get('/balance-connection')
def balance_connection():
    """Verify credentials without acknowledging, deleting, or returning match data."""
    import balance, owner_auth, web_crossplay
    if not balance.authorized(): return {},404,{'Cache-Control':'no-store'}
    owner_ok=owner_auth.ack_authorized()
    return {'schemaVersion':1,'balanceAuthenticated':True,
            'ownerConfigured':owner_auth.configured(),'ownerAuthenticated':owner_ok,
            'autoRecordBalance':web_crossplay.auto_record_balance(),
            'cleanupAuthorized':owner_ok or not owner_auth.hosted()},200,{'Cache-Control':'no-store'}

@bp.route('/balance-recording',methods=['GET','POST'])
def balance_recording_control():
    import balance, owner_auth, balance_recording
    if not balance.authorized() or not owner_auth.ack_authorized():return {'error':'Balance token and owner password required'},403
    try:
        if request.method=='POST':
            data=request.get_json(silent=True)
            if not isinstance(data,dict) or type(data.get('paused')) is not bool:return {'error':'Expected paused boolean'},400
            value=balance_recording.set_paused(data['paused'])
        else:value=balance_recording.status()
        return value,200,{'Cache-Control':'no-store'}
    except Exception:return {'error':'Recording policy unavailable; no change confirmed'},503
