"""Opt-in, operator-configured native route aliases; never expose admin routes.
A URL is a declared compatibility profile, not proof of installed content.
"""
import json, os, re, time
from threading import Lock

SLUG = re.compile(r'[a-z0-9][a-z0-9-]{0,47}\Z')
HEX = re.compile(r'[a-f0-9]{64}\Z')
GATS = '/l/plantsvszombiesheroes-android-live.json'
PATH = re.compile(r'/mods/([^/]+)(/.*)\Z')
NATIVE = re.compile(r'/(?:matchmaking/v1/(?:makeMatch|matchPoll|joinMatch|cancelMatch|queryStats|createChallenge)|pvp/v1/(?:initGame|pvpSendUpdate|pvpPoll|history|playerPvpData|gameComplete|winGame(?:/[a-f0-9]{64})?))\Z')

def aliases():
    x=json.loads(os.environ.get('PVZH_NATIVE_VERSION_ROUTES') or '{}')
    if not isinstance(x,dict) or len(x)>128 or any(not isinstance(k,str) or not SLUG.fullmatch(k) or not isinstance(v,str) or not HEX.fullmatch(v) for k,v in x.items()):
        raise ValueError('PVZH_NATIVE_VERSION_ROUTES must map up to 128 slugs to registered profile IDs')
    return x

_cache={}; _lock=Lock()
def lookup(profile_id):
    import hybrid_versions
    with _lock:
        now=time.monotonic(); hit=_cache.get(profile_id)
        if hit and now-hit[0]<60:return hit[1]
        p=hybrid_versions.get(profile_id)
        if p:
            if len(_cache)>=128:_cache.clear()
            _cache[profile_id]=(now,p)
        return p

class NativeVersionRoutes:
    def __init__(self, app):
        self.app=app; self.aliases=aliases()
    def __call__(self,environ,start_response):
        path=environ.get('PATH_INFO','')
        if not path.startswith('/mods/'):return self.app(environ,start_response)
        m=PATH.fullmatch(path)
        if not m or m[1] not in self.aliases or not (m[2]==GATS or NATIVE.fullmatch(m[2])):
            start_response('404 Not Found',[('Content-Type','application/json'),('Cache-Control','no-store')]);return [b'{"error":"Unknown version route"}']
        # Keep native Flask endpoint names and root_url prefix; no header supplied by a caller is trusted.
        environ=environ.copy();environ['SCRIPT_NAME']=environ.get('SCRIPT_NAME','')+'/mods/'+m[1];environ['PATH_INFO']=m[2];environ['pvzh.version_profile']=self.aliases[m[1]]
        return self.app(environ,start_response)

def selected():
    from flask import g
    return getattr(g,'pvzh_route_profile',None)

def bind_request():
    from flask import g,request
    pid=request.environ.get('pvzh.version_profile')
    if not pid:return None
    try:p=lookup(pid)
    except Exception:return {'error':'Version registry unavailable'},503
    if not p:return {'error':'Registered version unavailable'},404
    g.pvzh_route_profile=p
    reported=request.headers.get('X-PvZH-Content-SHA256','')
    if reported and (p['identityKind']!='native' or reported!=p['digest']):
        return {'ty':'MatchFailed','error':'CardDataMismatch'},409
    return None
