"""Operator-owned registry. A profile is an assertion, not native attestation."""
import hashlib, json, re, os
from pathlib import Path
from utils import r
KEY='hybrid:v2:profiles'
HEX=re.compile(r'[0-9a-f]{64}\Z')

def profile(x):
    digest=x.get('digest'); kind=x.get('identityKind'); version=x.get('versionId'); mode=x.get('rulesetMode'); label=x.get('label'); protocol=x.get('protocol','casual-v1')
    if not isinstance(digest,str) or not HEX.fullmatch(digest) or kind not in ('native','catalog') or mode not in ('stock','custom') or protocol!='casual-v1':raise ValueError('Unsupported profile identity or protocol')
    if not isinstance(version,str) or not re.fullmatch(r'(?:stock|custom|[pv]-[0-9a-f]{64})',version):raise ValueError('Invalid version ID')
    if kind=='native' and version not in ('custom','p-'+digest):raise ValueError('Native fingerprint/version conflict')
    if kind=='catalog' and version.startswith('p-'):raise ValueError('Native package requires native identity')
    if not isinstance(label,str) or not 1<=len(label)<=120 or not label.isprintable():raise ValueError('Invalid version label')
    identity={'digest':digest,'identityKind':kind,'versionId':version,'rulesetMode':mode,'protocol':protocol}
    key=hashlib.sha256(json.dumps(identity,sort_keys=True,separators=(',',':')).encode()).hexdigest()
    return {'profileId':key,**identity,'label':label}

def file_path():
    raw=os.environ.get('PVZH_HYBRID_REGISTRY_FILE')
    return Path(raw) if raw else None

def load_file(path):
    if not path.exists():return {}
    return json.loads(path.read_text(encoding='utf8'))

def all_profiles():
    path=file_path()
    return list(load_file(path).values()) if path else [json.loads(v) for v in r.hgetall(KEY).values()]

def get(key):
    if not isinstance(key,str) or not HEX.fullmatch(key):return None
    path=file_path()
    if path:return load_file(path).get(key)
    v=r.hget(KEY,key);return json.loads(v) if v else None

def register(x):
    p=profile(x);old=get(p['profileId'])
    if old:return old
    # Caller holds the matchmaking lock. Bound operator registry size.
    if len(all_profiles())>=128:raise ValueError('Registry full (128 versions)')
    path=file_path()
    if path:
        path.parent.mkdir(parents=True,exist_ok=True)
        data=load_file(path);data[p['profileId']]=p
        temp=path.with_suffix('.tmp')
        with temp.open('w',encoding='utf8') as f:
            json.dump(data,f,separators=(',',':'));f.flush();os.fsync(f.fileno())
        os.replace(temp,path)
    else:r.hset(KEY,mapping={p['profileId']:json.dumps(p,separators=(',',':'))})
    return p
