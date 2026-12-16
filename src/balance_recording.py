"""Persistent operator-controlled Balance recording gate.

Does not purge the completed outbox, disable export authentication, or affect
live gameplay/spectator transport. Matches spanning a pause are excluded.
"""
import json
from utils import r

KEY='pvzh:balance:v1:recording-policy'
_DEFAULT={'paused':False,'cutoff':0,'changedAt':0}

def status():
    raw=r.get(KEY)
    if raw is None:return dict(_DEFAULT)
    data=json.loads(raw)
    if type(data.get('paused')) is not bool or not isinstance(data.get('cutoff'),(int,float)):raise ValueError('Invalid recording policy')
    return data

# Redis TIME and a single atomic update avoid worker-local clocks and
# lost concurrent pause/resume updates. Repeating a setting is idempotent.
_CHANGE=r.register_script("""
local raw=redis.call('GET',KEYS[1])
local state=raw and cjson.decode(raw) or {paused=false,cutoff=0,changedAt=0}
local paused=ARGV[1]=='1'
if state.paused~=paused then
 local t=redis.call('TIME')
 local now=tonumber(t[1])+tonumber(t[2])/1000000
 state.paused=paused
 state.changedAt=now
 state.cutoff=now
 redis.call('SET',KEYS[1],cjson.encode(state))
end
return cjson.encode(state)
""")

def set_paused(paused):
    if type(paused) is not bool:raise ValueError('Expected paused boolean')
    return json.loads(_CHANGE(keys=[KEY],args=['1' if paused else '0']))

def accepting(started_at=None):
    try:
        s=status()
        return not s['paused'] and (started_at is None or started_at>=s['cutoff'])
    except Exception:
        # Fail closed for new recording, not for export of saved records.
        return False

def match_accepting(match_id):
    """Remember the first native initialization, even if recording is paused."""
    try:
        key='pvzh:balance:v1:match-policy:'+match_id
        raw=r.get(key)
        if raw is None:
            s=status()
            stamp=r.time()
            now=float(stamp[0])+float(stamp[1])/1000000
            r.set(key,json.dumps({'startedAt':now,'allowed':not s['paused']}),nx=True,ex=7200)
            raw=r.get(key)
        value=json.loads(raw)
        return value['allowed'] and accepting(value['startedAt'])
    except Exception:return False
